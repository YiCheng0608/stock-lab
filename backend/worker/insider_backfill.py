"""Insider holdings, pledges and transfer declarations of the research DB (Issue #1133).

Five feeds, one ``insider backfill`` command (#1129 decision 7233121423; the
last two #1330):

- ``irb110``: siis ``IRB110`` (董事、監察人、經理人及百分之十以上大股東股權異動彙總表),
  ``GET https://siis.twse.com.tw/publish/<sii|otc>/<民國年>IRB110_<MM>.HTM``, one
  request a market and month from 2003-08, into ``insider_holdings_monthly``.
- ``irb130``: the same for ``IRB130`` (質權設定彙總表), into
  ``insider_pledges_monthly``.
- ``t56sb21``: MOPS ``ajax_t56sb21`` (內部人持股轉讓事前申報彙總表), one POST a
  market and month from 2002-01 (``smonth=emonth=MM``; a whole year at once
  answered 資料筆數過多, half a table or nothing for the listed board's big
  years, #1133 decision 7273498590), into ``insider_transfer_declarations``.
- ``irb100``: siis ``IRB100`` (董事、監察人持股不足法定成數彙總表) and ``irb210``
  (持股不足法定成數連續達 3 個月以上彙總表), the same GET as IRB110, into
  ``director_shortfall_monthly``: one row a code of the report, kept with
  ``instrument_id`` NULL when no instrument matches.  An IRB100 header without
  company rows is a month of none (``empty``, a success of 0 rows); an IRB210
  whose columns' spans (``105/04-06``) do not end in the month asked fails.

A module of its own, not ``worker.valuation_backfill``: these are monthly HTML
answers, not daily JSON (decision 7233473609).  What it shares is imported from
there: the quiet hours, the request interval and ``read_raw``.

Each feed, market and month is one ``ingestion_runs`` row (``RUN_TYPE``, request
key ``insider_backfill:<feed>:<market>:<YYYY-MM>``): the manifest.  A report
month already ``success`` is not asked again; a ``t56sb21`` month is not asked
again once it was asked after it ended (the month still running is asked again,
its rows replaced).  The yearly ``t56sb21`` units of #1133 (key ``…:<YYYY>``)
are left as they were; a month asked now replaces their rows of that month.
A siis 404 is ``not_published`` (a month not made yet), never a failure, and is
asked again on the next run; a ``t56sb21`` 404 fails (the endpoint moved).  ``reapply`` sends no request: it rereads the stored raw of
every unit that has one and rewrites the rows (``changed 0`` when nothing
differs).  One commit a unit, so a stopped run resumes.

Nothing is guessed: a siis file whose header 資料年月 is not the month asked, whose
columns are not the known ones or with a number that does not read, and a
``t56sb21`` answer whose rows are not its 總計 N 筆 (or without it: half an
answer), fail the whole unit; nothing of it is written.  An answer of MOPS's block page (查詢過於頻繁, ``BLOCK_MARKERS``)
stops the feed.  A 0 of the answer is 0, a blank is NULL; the share counts of a
``t56sb21`` row filed before ``PLACEHOLDER_BEFORE`` whose share cells are all 0
or blank are NULL (decision 7235256756).

The codes go to the research DB's instruments with a bar in the month (of the
report, or of the filing), the report's board first and the other one next (a
company that moved board that month is listed in the new one's report); a code
without one is counted (``unmatched``), never created.

A name starting with digits runs into its code in a report's first cell
("6741" then "91…" reads ``674191``, #1191).  A 6-digit code is read as its first
4 digits only when all of these hold (``split_code``), and the row is counted
(``code_split_rows``); otherwise it stays ``unmatched``, nothing guessed:

- the 6 digits are no instrument of the research DB;
- the first 4 are an instrument with a bar in the month that no other row of the
  same report has;
- the last 2 digits and the name begin as that instrument's name does
  (``same_name_start``: NFKC, no whitespace, upper case, the first
  ``NAME_PREFIX`` characters, at least 2).

Requests: at least ``REQUEST_INTERVAL_SECONDS`` apart on a host; none between
``QUIET_START`` and ``QUIET_END`` Taipei nor within ``EVEN_HOUR_MARGIN`` of an
even hour (the run waits); ``ABORT_AFTER_FAILURES`` failed requests in a row to
one host stop the run.  Only on the research database
(``quarterly_xbrl.research_refusal``), holding maintenance mode (``worker.cli``).
"""

from __future__ import annotations

import base64
import html as html_lib
import re
import time
import unicodedata
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable
from urllib.parse import urlencode

import httpx
from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from app.clock import utcnow
from app.models import (
    DirectorShortfallMonthly,
    IngestionRun,
    InsiderHoldingsMonthly,
    InsiderPledgesMonthly,
    InsiderTransferDeclaration,
    Instrument,
    MarketBar,
    RawPayload,
)
from worker import pipeline, sources
from worker.monthly_revenue import BLOCK_MARKERS
from worker.sources import OfficialDataError
from worker.valuation_backfill import (
    ABORT_AFTER_FAILURES,
    MAX_LISTED,
    REQUEST_INTERVAL_SECONDS,
    TAIPEI,
    in_quiet_hours,
    read_raw,
    seconds_to_quiet_end,
)

SIIS_ENDPOINT = (
    "https://siis.twse.com.tw/publish/{market}/{roc}IRB{report}_{month:02d}.HTM"
)
T56SB21_ENDPOINT = "https://mopsov.twse.com.tw/mops/web/ajax_t56sb21"

# docs/DATA_SOURCES.md 各來源最早可得 (#1129): IRB110/IRB130 from 資料年月 9208 (a
# 404 before), t56sb21 rows from 2002-08-01 (2001 answers 無持股轉讓之情形).
IRB_FIRST_MONTH = date(2003, 8, 1)
T56SB21_FIRST_MONTH = date(2002, 1, 1)
# Decision 7235256756 (#1133): before this, a row whose share cells are all 0
# or blank is the site's placeholder; its share counts are kept NULL.
PLACEHOLDER_BEFORE = date(2003, 5, 1)

RUN_TYPE = "insider_backfill_period"
REQUEST_KEY = "insider_backfill:{feed}:{market}:{period}"
MARKETS = {"sii": "TWSE", "otc": "TPEx"}
OTHER_EXCHANGE = {"TWSE": "TPEx", "TPEx": "TWSE"}
INSTRUMENT_TYPES = ("stock", "ipo")
# Around each even hour the production news job runs (task file of #1133).
EVEN_HOUR_MARGIN = timedelta(minutes=10)
RETRY_DELAYS_SECONDS = (5.0, 10.0, 20.0)
USER_AGENT = "taiwan-stock-research/0.1"
NO_TRANSFER = "無持股轉讓之情形"


class LayoutError(OfficialDataError):
    """The answer is not one this reads; nothing of the unit is written."""


class Blocked(OfficialDataError):
    """MOPS answered its block page: the feed stops."""


@dataclass(frozen=True)
class Feed:
    name: str
    declarations: bool  # t56sb21: rows of filings, not a monthly report
    table: type
    source: str  # the rows' source
    raw_source: str  # raw_payloads.source and the raw directory
    shortfall: bool = False  # IRB100/IRB210: rows keyed by code, unmatched kept


FEEDS: dict[str, Feed] = {
    feed.name: feed
    for feed in (
        Feed("irb110", False, InsiderHoldingsMonthly, "siis_irb110", "siis"),
        Feed("irb130", False, InsiderPledgesMonthly, "siis_irb130", "siis"),
        Feed("t56sb21", True, InsiderTransferDeclaration, "mops_t56sb21", "mops"),
        Feed("irb100", False, DirectorShortfallMonthly, "siis_irb100", "siis", True),
        Feed("irb210", False, DirectorShortfallMonthly, "siis_irb210", "siis", True),
    )
}


@dataclass(frozen=True)
class Answer:
    status: int
    content: bytes


# --- requests -------------------------------------------------------------------


def request_of(
    feed: str, market: str, period: date
) -> tuple[str, str, dict[str, str] | None]:
    """(method, url, form) of a unit; ``period`` is the month's first day."""

    roc = period.year - 1911
    if feed == "t56sb21":
        form = {
            "step": "1",
            "TYPEK": market,
            "year": str(roc),
            "smonth": f"{period.month:02d}",
            "emonth": f"{period.month:02d}",
            "sstep": "1",
            "firstin": "true",
        }
        return "POST", T56SB21_ENDPOINT, form
    url = SIIS_ENDPOINT.format(
        market=market, roc=roc, report=feed[3:], month=period.month
    )
    return "GET", url, None


def raw_endpoint(url: str, form: dict[str, str] | None) -> str:
    """The endpoint kept in raw_payloads: a POST's form after ``?``."""

    return f"{url}?{urlencode(form)}" if form else url


def fetch_official(
    method: str,
    url: str,
    form: dict[str, str] | None,
    *,
    timeout_seconds: float = 60.0,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[Answer, int]:
    """One request (its retries); the answer and the retries made.

    A transport error, 429 or 5xx is asked again after ``RETRY_DELAYS_SECONDS``;
    a 200 or 404 is the answer; any other status fails.
    """

    retries = 0
    for attempt in range(len(RETRY_DELAYS_SECONDS) + 1):
        try:
            if method == "POST":
                response = httpx.post(
                    url,
                    data=form,
                    timeout=timeout_seconds,
                    headers={"User-Agent": USER_AGENT},
                    verify=sources.official_tls_verify(url),
                )
            else:
                response = httpx.get(
                    url,
                    timeout=timeout_seconds,
                    headers={"User-Agent": USER_AGENT},
                    verify=sources.official_tls_verify(url),
                )
        except httpx.TransportError as exc:
            if attempt >= len(RETRY_DELAYS_SECONDS):
                raise OfficialDataError(
                    f"transport retry exhausted: {url}"
                    f" ({sources.transport_failure_detail(exc)})"
                ) from exc
        else:
            if response.status_code in (200, 404):
                return Answer(response.status_code, response.content), retries
            if response.status_code != 429 and response.status_code < 500:
                raise OfficialDataError(
                    f"official endpoint answered {response.status_code}: {url}"
                )
            if attempt >= len(RETRY_DELAYS_SECONDS):
                raise OfficialDataError(
                    f"retry exhausted ({response.status_code}): {url}"
                )
        sleep(RETRY_DELAYS_SECONDS[attempt])
        retries += 1
    raise OfficialDataError(f"retry budget exhausted: {url}")


def seconds_to_wait(moment: datetime) -> float:
    """How long to wait before a request at ``moment``: 0 when it may go."""

    if in_quiet_hours(moment):
        return max(1.0, seconds_to_quiet_end(moment))
    aware = moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    local = aware.astimezone(TAIPEI)
    hour = local.replace(minute=0, second=0, microsecond=0)
    nearest_even = hour if hour.hour % 2 == 0 else hour + timedelta(hours=1)
    if nearest_even - EVEN_HOUR_MARGIN <= local < nearest_even + EVEN_HOUR_MARGIN:
        return max(1.0, (nearest_even + EVEN_HOUR_MARGIN - local).total_seconds())
    return 0.0


# --- the stored answer ------------------------------------------------------------


def raw_document(
    method: str, url: str, form: dict[str, str] | None, answer: Answer
) -> dict[str, Any]:
    """What the raw keeps: the request and the answer's bytes as they came."""

    return {
        "endpoint": url,
        "method": method,
        "form": form,
        "status": answer.status,
        "content_base64": base64.b64encode(answer.content).decode("ascii"),
    }


def answer_bytes(document: Any) -> bytes:
    if not isinstance(document, dict) or not isinstance(
        document.get("content_base64"), str
    ):
        raise LayoutError("the raw is not an insider_backfill capture")
    return base64.b64decode(document["content_base64"], validate=True)


def decode_siis(content: bytes) -> tuple[str, str]:
    """(text, encoding) of a siis file: UTF-16 by its BOM, else Big5 (cp950).

    The Big5 files have a few characters cp950 does not map in company names
    (#1129); those become U+FFFD, the codes and numbers are ASCII.
    """

    if content[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return content.decode("utf-16"), "utf-16"
    return content.decode("cp950", errors="replace"), "cp950"


# --- cells --------------------------------------------------------------------

_TAG = re.compile(r"<[^>]+>")
_SPACE = re.compile(r"\s+")
_SHARES = re.compile(r"\d{1,3}(?:,\d{3})*|\d+")
_PCT = re.compile(r"\d+(?:\.\d+)?")
_ROC_DAY = re.compile(r"(\d{2,3})/(\d{1,2})/(\d{1,2})")
_CODE = re.compile(r"(\d{4,6})(\D.*)?", re.S)


def cell_text(cell: str) -> str:
    text = html_lib.unescape(_TAG.sub(" ", cell)).replace("\xa0", " ")
    return _SPACE.sub(" ", text).strip()


def shares(text: str) -> int | None:
    if text == "":
        return None
    if not _SHARES.fullmatch(text):
        raise LayoutError(f"unreadable share count {text!r}")
    return int(text.replace(",", ""))


def percent(text: str) -> float | None:
    if text == "":
        return None
    if not _PCT.fullmatch(text):
        raise LayoutError(f"unreadable percentage {text!r}")
    return float(text)


def roc_day(text: str) -> date:
    match = _ROC_DAY.fullmatch(text.strip())
    if not match:
        raise LayoutError(f"unreadable date {text!r}")
    try:
        return date(
            int(match.group(1)) + 1911, int(match.group(2)), int(match.group(3))
        )
    except ValueError as exc:
        raise LayoutError(f"unreadable date {text!r}") from exc


def _rows_of(table: str, tag: str) -> list[list[str]]:
    """The cells (``tag``: td or th) of each ``<tr>`` of ``table``, as raw HTML."""

    cell = re.compile(rf"<{tag}\b[^>]*>(.*?)</{tag}>", re.S | re.I)
    return [
        cell.findall(row)
        for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", table, re.S | re.I)
    ]


# --- siis IRB110 / IRB130 -------------------------------------------------------

# The header rows' text without spaces and tags, as the files of 9208..11510 have
# it (#1129: 15 files, 2003..2026, both boards, both encodings).
IRB_HEADERS = {
    "irb110": (
        "公司名稱|實際發行股票總額|董事、監察人本月份|佔股份總額%|經理人本月份實際持有股數"
        "|百分之十以上大股東本月份實際持有股數|增加股數|減少股數|實際持有股數"
    ),
    "irb130": (
        "公司名稱|董事、監察人本月份|佔持股比例%|經理人本月份實際持有股數"
        "|百分之十以上大股東本月份實際持有股數|經理人及百分之十以上大股東已設定股數"
        "|佔持股比例%|實際持有股數|設定股數|解除股數|累計設定股數"
    ),
}
IRB_COLUMNS = {
    "irb110": (
        ("shares_issued", shares),
        ("director_increase", shares),
        ("director_decrease", shares),
        ("director_held", shares),
        ("director_held_pct", percent),
        ("manager_held", shares),
        ("major_holder_held", shares),
    ),
    "irb130": (
        ("director_held", shares),
        ("director_pledge_set", shares),
        ("director_pledge_released", shares),
        ("director_pledged", shares),
        ("director_pledged_pct", percent),
        ("manager_held", shares),
        ("major_holder_held", shares),
        ("manager_major_pledged", shares),
        ("manager_major_pledged_pct", percent),
    ),
}
_YM = re.compile(r"資\s*料\s*年\s*月\s*[:：]\s*(\d{4,5})")
_DATA_DAY = re.compile(r"資\s*料\s*日\s*期\s*[:：]\s*(\d{2,3}/\d{1,2}/\d{1,2})")
_REPORT = re.compile(r"\[(IRB\d{3})\]")


def _header_text(cells: list[str]) -> str:
    return "|".join(_SPACE.sub("", cell_text(c)) for c in cells)


# Four ways the official files break the layout above (#1133 report 7273538199,
# #1176).  Each is put right before the same checks of report, 資料年月, header
# and cells; a file still off fails whole.
#
# A: a name cut to its cell's width ends in half a Big5 character, which the
#    file writes as "?" over the "<" of its "</TD>": "4107邦特(原?/TD>".  In a
#    row's first cell (the name's), and only there (nothing but text since its
#    "<TD>"), "?/TD>" is read as "</TD>"; the rows so put right are counted
#    (``repaired_rows``).  One in a number's cell is not a cut name: left as it
#    is, its row has a cell too few and the file fails.
# B: Word's layout: ``<table class=MsoNormalTable border=1 cellpadding=0
#    style=…>`` and inline ``<span …>`` splitting 資 料 年 月; the spans go.
# C: the header written as character references (&#36039; for 資): report,
#    資料年月 and 資料日期 are looked for in the unescaped text.
# D: the table's attributes quoted (``<table border="" align="center">``)
#    with a ``<tbody>``.
_SPAN = re.compile(r"</?span\b[^>]*>", re.I)
_TABLE_OPENING = re.compile(r"<table\b([^>]*)>", re.I)
_TABLE_END = re.compile(r"</table>", re.I)
_ATTRIBUTE = re.compile(
    r"""([a-z][\w:-]*)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+)))?""", re.I
)
_CUT_NAME_END = re.compile(r"(<tr\b[^>]*>\s*<td\b[^>]*>[^<]*)\?/td>", re.I)
# Word's smart tags around a date (#1364): the OTC IRB100 and IRB210 of 2013-06
# write 資料日期's day as ``<st1:chsdate …>102/07/19</st1:chsdate>``.
_SMART_TAG = re.compile(r"</?st1:[a-z]+\b[^>]*>", re.I)


def _attributes(opening: str) -> dict[str, str]:
    """A tag's attributes, names and values lowercased, quotes dropped."""

    return {
        match.group(1).lower(): "".join(v or "" for v in match.group(2, 3, 4)).lower()
        for match in _ATTRIBUTE.finditer(opening)
    }


def _data_table(attributes: dict[str, str]) -> bool:
    """The report's table: ``<table border align=center>`` (quoted or not), or
    Word's bordered one (B); not the notes' ``border=0`` one."""

    if attributes == {"border": "", "align": "center"}:
        return True
    word = {k: v for k, v in attributes.items() if k != "style"}
    return word == {"class": "msonormaltable", "border": "1", "cellpadding": "0"}


def _data_tables(text: str) -> list[str]:
    """The bodies of the data tables: from each opening ``_data_table`` takes
    to the next ``</table>`` (one inside another table is found too)."""

    tables = []
    for opening in _TABLE_OPENING.finditer(text):
        if not _data_table(_attributes(opening.group(1))):
            continue
        end = _TABLE_END.search(text, opening.end())
        tables.append(text[opening.end() : end.start() if end else len(text)])
    return tables


def _repair_cut_names(table: str) -> tuple[str, int]:
    """``table`` with A's "?/TD>" of a row's first cell read as "</TD>"; the
    rows put right."""

    return _CUT_NAME_END.subn(r"\1</td>", table)


def _siis_text(
    feed: str, content: bytes, month: date, *, smart_tags: bool = False
) -> tuple[str, str, date, bool]:
    """(text, encoding, 資料日期, whether 資料日期 was read through Word's smart
    tags) of a siis file whose report and 資料年月 are the ones asked; its
    scripts and Word's spans (B) gone.  ``smart_tags`` (IRB100, IRB210) reads a
    資料日期 found nowhere else with Word's smart tags left out."""

    text, encoding = decode_siis(content)
    text = re.sub(r"<script\b.*?</script>", "", text, flags=re.S | re.I)
    # Word's layout (B) splits the header's words with inline spans.
    text = _SPAN.sub("", text)
    # Some files write the header as character references (C).
    head = html_lib.unescape(text)
    report = _REPORT.search(head)
    if not report or report.group(1).lower() != feed:
        raise LayoutError(f"not an {feed.upper()} file")
    ym = _YM.search(head)
    if not ym:
        raise LayoutError("no 資料年月")
    roc_ym = ym.group(1)
    reported = (int(roc_ym[:-2]) + 1911, int(roc_ym[-2:]))
    if reported != (month.year, month.month):
        raise LayoutError(f"資料年月 {roc_ym} is not {month:%Y-%m}")
    day = _DATA_DAY.search(head)
    tagged = False
    if not day and smart_tags:
        day = _DATA_DAY.search(_SMART_TAG.sub("", head))
        tagged = day is not None
    if not day:
        raise LayoutError("no 資料日期")
    return text, encoding, roc_day(day.group(1)), tagged


def parse_irb(feed: str, content: bytes, month: date) -> dict[str, Any]:
    """{encoding, data_as_of, rows: {code: values}, six_digit_rests: {code: the
    cell after it}, names_replaced, repaired_rows} of a siis file."""

    text, encoding, data_as_of, _tagged = _siis_text(feed, content, month)
    tables = _data_tables(text)
    if len(tables) != 1:
        raise LayoutError(f"{len(tables)} data tables, expected 1")
    table, repaired = _repair_cut_names(tables[0])
    rows = _rows_of(table, "td")
    columns = IRB_COLUMNS[feed]
    if (
        len(rows) < 2
        or "|".join(_header_text(r) for r in rows[:2]) != IRB_HEADERS[feed]
    ):
        raise LayoutError("unknown columns")
    parsed: dict[str, dict[str, Any]] = {}
    rests: dict[str, str] = {}
    replaced = 0
    for cells in rows[2:]:
        if len(cells) != len(columns) + 1:
            raise LayoutError(f"a row of {len(cells)} cells: {cells[:1]!r}")
        first = cell_text(cells[0])
        match = _CODE.fullmatch(first)
        if not match:
            raise LayoutError(f"a row without a code: {first[:12]!r}")
        code = match.group(1)
        if code in parsed:
            raise LayoutError(f"code {code} is listed twice")
        if "\ufffd" in first:
            replaced += 1
        if len(code) == 6:
            # The rest of the cell, for a name that starts with digits (#1191).
            rests[code] = match.group(2) or ""
        parsed[code] = {
            name: read(cell_text(cell))
            for (name, read), cell in zip(columns, cells[1:])
        }
    if not parsed:
        raise LayoutError("the table has no rows")
    return {
        "encoding": encoding,
        "data_as_of": data_as_of,
        "rows": parsed,
        "six_digit_rests": rests,
        "names_replaced": replaced,
        "repaired_rows": repaired,
    }


# --- siis IRB100 / IRB210 (#1330) ---------------------------------------------------

SHORTFALL_FIELDS = (
    "required",
    "held",
    "representative_custody",
    "trust",
    "shortfall",
)
IRB100_COLUMNS = (
    "shares_issued",
    *(f"director_{field}" for field in SHORTFALL_FIELDS),
    *(f"supervisor_{field}" for field in SHORTFALL_FIELDS),
)
# The first header row, as the files of 9208..11510 have it (#1330: 92, 95, 99,
# 105, 112, 115 of the listed board, 92, 99, 105 (Word's) and 115 of the OTC one):
# 全體監察, 全體監察人 or 全體監察人 (不包含獨立監察人).
IRB100_GROUPS = re.compile(
    r"\|全體董事\(不包含獨立董事\)\|全體監察(?:\(不包含獨立監察人\)|人(?:\(不包含獨立監察人\))?)"
    r"\|持股不足已通知其董監"
)
_HOLDER_HEADER = (
    "應持有股數|本人實際持有股數|法人代表人分戶集保股數|保留運用決定權信託股數|不足股數"
)
IRB100_HEADER = f"公司名稱|已發行股份總額|{_HOLDER_HEADER}|{_HOLDER_HEADER}"
IRB210_COLUMNS = 12  # 連續持股不足之期間, 達 3..12 個月, 逾1年以上
_TABLE_ROW = re.compile(r"<tr\b[^>]*>(.*?)</tr>", re.S | re.I)
_ANY_CELL = re.compile(r"<(t[hd])\b[^>]*>(.*?)</\1>", re.S | re.I)
# The companies of an IRB210 cell: one a line, ``<br>`` (or Word's paragraphs).
_COMPANY_BREAK = re.compile(r"<br\b[^>]*>|</?p\b[^>]*>", re.I)
_LISTED_COMPANY = re.compile(r"(\d{4,6})\s+(\S.*)")
# Another "code name" inside a name: two companies with no break between.
_ANOTHER_COMPANY = re.compile(r"\s\d{4,6}\s")
NO_COMPANY = ("", "無")


def _bare(cell: str) -> str:
    return _SPACE.sub("", cell_text(cell))


def _tables_naming(text: str, words: str) -> list[str]:
    """The bodies of the tables (each opening to the next ``</table>``) whose
    text has ``words``: the shortfall reports' tables are found by their
    header, as both Word's and the plain layout's attributes vary.  Such a
    table without its ``</table>`` is an answer cut short: it fails (a cut
    IRB100 would read as fewer companies, or none)."""

    tables = []
    for opening in _TABLE_OPENING.finditer(text):
        end = _TABLE_END.search(text, opening.end())
        body = text[opening.end() : end.start() if end else len(text)]
        if words in _SPACE.sub("", html_lib.unescape(_TAG.sub("", body))):
            if end is None:
                raise LayoutError("the data table has no </table> (cut short)")
            tables.append(body)
    return tables


_ROW_OPENING = re.compile(r"<tr\b[^>]*>", re.I)
_ROW_CLOSE = re.compile(r"</tr>", re.I)
_TD_CELL = re.compile(r"<td\b[^>]*>(.*?)</td>", re.S | re.I)
_TH_CELL = re.compile(r"<th\b[^>]*>(.*?)</th>", re.S | re.I)


def _shortfall_rows(table: str) -> tuple[list[str], int]:
    """The HTML of each ``<tr>`` of an IRB100 table, up to its ``</tr>``; a row
    the file left without its ``</tr>`` ends where the next ``<tr>`` (or the
    table) starts (#1364: two companies read as one row of 26 cells), and one
    with nothing in it before the next ``<tr>`` is no row (the listed board's
    2013-05 has a bare ``<tr>`` over a company's).  The rows so ended are
    counted."""

    openings = list(_ROW_OPENING.finditer(table))
    rows: list[str] = []
    unclosed = 0
    for index, opening in enumerate(openings):
        stop = openings[index + 1].start() if index + 1 < len(openings) else None
        body = table[opening.end() : stop]
        close = _ROW_CLOSE.search(body)
        if close:
            rows.append(body[: close.start()])
            continue
        unclosed += 1
        if body.strip():
            rows.append(body)
    return rows, unclosed


def _trailing_notes(rows: list[str]) -> int:
    """How many of the last rows are the notes under the table, read into it
    when the file left out the data table's ``</table>`` (#1364): rows of
    ``<th>`` only after the last company, the first of them starting with 註.
    Rows like them anywhere else are left to fail."""

    end = len(rows)
    while (
        end > 2
        and not _TD_CELL.search(rows[end - 1])
        and _TH_CELL.search(rows[end - 1])
    ):
        end -= 1
    if end == len(rows):
        return 0
    first = _TH_CELL.search(rows[end])
    if first is None or not _bare(first.group(1)).startswith("註"):
        return 0
    return len(rows) - end


def _published_after(data_as_of: date, month: date) -> date:
    """資料日期 of a shortfall report: after its month, or the file fails (a
    day T uses ``data_as_of < T``; a date inside the month would look ahead)."""

    if data_as_of <= month_end(month):
        raise LayoutError(f"資料日期 {data_as_of} is not after {month:%Y-%m}")
    return data_as_of


def parse_irb100(content: bytes, month: date) -> dict[str, Any]:
    """{encoding, data_as_of, rows: {code: values with name and notified},
    six_digit_rests, names_replaced, repaired_rows, unclosed_rows, note_rows,
    tagged_data_day} of an IRB100 file; a header with no company rows is a
    month of none.  Three of the official files' breaks are put right and
    counted (#1364): a row without its ``</tr>`` (``_shortfall_rows``), the
    notes read into a table without its ``</table>`` (``_trailing_notes``) and
    資料日期 in Word's smart tag (``_siis_text``); a file off the layout
    otherwise fails whole."""

    text, encoding, data_as_of, tagged = _siis_text(
        "irb100", content, month, smart_tags=True
    )
    _published_after(data_as_of, month)
    tables = _tables_naming(text, "應持有股數")
    if len(tables) != 1:
        raise LayoutError(f"{len(tables)} data tables, expected 1")
    table, repaired = _repair_cut_names(tables[0])
    row_html, unclosed = _shortfall_rows(table)
    notes = _trailing_notes(row_html)
    rows = [_TD_CELL.findall(row) for row in row_html[: len(row_html) - notes]]
    if (
        len(rows) < 2
        or not IRB100_GROUPS.fullmatch(_header_text(rows[0]))
        or _header_text(rows[1]) != IRB100_HEADER
    ):
        raise LayoutError("unknown columns")
    parsed: dict[str, dict[str, Any]] = {}
    rests: dict[str, str] = {}
    replaced = 0
    for cells in rows[2:]:
        if len(cells) != len(IRB100_COLUMNS) + 2:
            raise LayoutError(f"a row of {len(cells)} cells: {cells[:1]!r}")
        first = cell_text(cells[0])
        match = _CODE.fullmatch(first)
        if not match:
            raise LayoutError(f"a row without a code: {first[:12]!r}")
        code = match.group(1)
        if code in parsed:
            raise LayoutError(f"code {code} is listed twice")
        if "\ufffd" in first:
            replaced += 1
        if len(code) == 6:
            rests[code] = match.group(2) or ""
        parsed[code] = {
            "name": (match.group(2) or "").strip() or None,
            **{
                name: shares(cell_text(cell))
                for name, cell in zip(IRB100_COLUMNS, cells[1:-1])
            },
            "notified": cell_text(cells[-1]) or None,
        }
    return {
        "encoding": encoding,
        "data_as_of": data_as_of,
        "rows": parsed,
        "six_digit_rests": rests,
        "names_replaced": replaced,
        "repaired_rows": repaired,
        "unclosed_rows": unclosed,
        "note_rows": notes,
        "tagged_data_day": tagged,
    }


def _months_back(month: date, count: int) -> date:
    index = month.year * 12 + month.month - 1 - count
    return date(index // 12, index % 12 + 1, 1)


def irb210_period(month: date, months: int) -> str:
    """The span a column of IRB210 prints: ``105/04-06``, ``104/12-105/06``."""

    first = _months_back(month, months - 1)
    start = f"{first.year - 1911}/{first.month:02d}"
    if first.year == month.year:
        return f"{start}-{month.month:02d}"
    return f"{start}-{month.year - 1911}/{month.month:02d}"


def irb210_header(month: date) -> list[str]:
    return [
        "連續持股不足之期間",
        *(f"連續不足達{k}個月{irb210_period(month, k)}" for k in range(3, 13)),
        "連續不足逾1年以上",
    ]


def parse_irb210(content: bytes, month: date) -> dict[str, Any]:
    """{encoding, data_as_of, rows: {code: name and months}, …} of an IRB210
    file: one row of columns (3..12 months, each with its span ending in the
    month, and 逾1年以上) and one of the companies under each (``無`` or blank
    when none)."""

    text, encoding, data_as_of, tagged = _siis_text(
        "irb210", content, month, smart_tags=True
    )
    _published_after(data_as_of, month)
    tables = _tables_naming(text, "連續持股")
    if len(tables) != 1:
        raise LayoutError(f"{len(tables)} data tables, expected 1")
    rows = [
        [cell for _tag, cell in _ANY_CELL.findall(row)]
        for row in _TABLE_ROW.findall(tables[0])
    ]
    if len(rows) != 2 or any(len(row) != IRB210_COLUMNS for row in rows):
        raise LayoutError(f"{[len(row) for row in rows]} cells, expected 2 x 12")
    if [_bare(cell) for cell in rows[0]] != irb210_header(month):
        raise LayoutError("unknown columns (or spans not ending in the month)")
    if _bare(rows[1][0]) != "公司名稱":
        raise LayoutError("unknown columns")
    parsed: dict[str, dict[str, Any]] = {}
    replaced = 0
    for months, cell in zip([*range(3, 13), None], rows[1][1:]):
        for line in _COMPANY_BREAK.split(cell):
            entry = cell_text(line)
            if entry in NO_COMPANY:
                continue
            match = _LISTED_COMPANY.fullmatch(entry)
            if not match:
                raise LayoutError(f"unreadable company {entry[:16]!r}")
            if _ANOTHER_COMPANY.search(f" {match.group(2)} "):
                raise LayoutError(f"two companies on one line {entry[:24]!r}")
            code = match.group(1)
            if code in parsed:
                raise LayoutError(f"code {code} is listed twice")
            replaced += "\ufffd" in entry
            parsed[code] = {
                "name": match.group(2).strip(),
                "consecutive_months": months,
                "consecutive_over_year": months is None,
            }
    return {
        "encoding": encoding,
        "data_as_of": data_as_of,
        "rows": parsed,
        "six_digit_rests": {},
        "names_replaced": replaced,
        "repaired_rows": 0,
        "unclosed_rows": 0,
        "note_rows": 0,
        "tagged_data_day": tagged,
    }


def parse_shortfall(feed: str, content: bytes, month: date) -> dict[str, Any]:
    if feed == "irb100":
        return parse_irb100(content, month)
    return parse_irb210(content, month)


# --- MOPS t56sb21 ----------------------------------------------------------------

T56_HEADERS = (
    "異動情形|申報日期|公司代號|公司名稱|申報人身分|姓名|預定轉讓方式及股數"
    "|每日於盤中交易最大得轉讓股數|受讓人|目前持有股數|預定轉讓總股數|預定轉讓後持股"
    "|有效轉讓期間|是否申報持股未完成轉讓"
    "|轉讓方式|轉讓股數|自有持股|保留運用決定權信託股數|自有持股|保留運用決定權信託股數"
    "|自有持股|保留運用決定權信託股數"
)
T56_CELLS = 18
_TOTAL = re.compile(r"總計[:：]\s*([\d,]+)\s*筆")
_PERIOD = re.compile(r"(\d{2,3}/\d{1,2}/\d{1,2})\s*~\s*(\d{2,3}/\d{1,2}/\d{1,2})")
SHARE_FIELDS = (
    "intraday_max_shares",
    "held_own",
    "held_trust",
    "planned_own",
    "planned_trust",
    "after_own",
    "after_trust",
)

_ROLE = re.compile(
    r"(?P<sub>子公司)?(?P<corp>法人)?(?P<base>董事|監察人|經理人|大股東|特定人)"
    r"(?P<rep>代表人)?(?P<rel>本人|配偶|未成年子女|利用他人名義持有者)"
    r"(?P<trust>\s*及由受託人持有者)?"
)
_BASE = {
    "董事": "director",
    "監察人": "supervisor",
    "經理人": "manager",
    "大股東": "major_holder",
    "特定人": "specific_person",
}
_RELATION = {
    "本人": "self",
    "配偶": "spouse",
    "未成年子女": "minor_child",
    "利用他人名義持有者": "nominee",
}


def split_role(role: str) -> tuple[str | None, str | None, int]:
    """(insider_type, relation, via_trustee) of a 申報人身分; NULLs when it does not split.

    ``法人董事代表人本人`` is a director's ``representative``; its 配偶, 未成年子女
    and 利用他人名義持有者 ``representative_spouse``, ``representative_minor_child``
    and ``representative_nominee``.
    """

    via_trustee = 1 if "及由受託人持有者" in role else 0
    match = _ROLE.fullmatch(role)
    if not match or bool(match["corp"]) != bool(match["rep"]):
        return None, None, via_trustee
    if match["corp"] and match["base"] not in ("董事", "監察人"):
        return None, None, via_trustee
    insider_type = ("subsidiary_" if match["sub"] else "") + _BASE[match["base"]]
    relation = _RELATION[match["rel"]]
    if match["corp"]:
        relation = (
            "representative" if relation == "self" else f"representative_{relation}"
        )
    return insider_type, relation, via_trustee


def _blocked(text: str) -> bool:
    upper = text.upper()
    return any(marker.upper() in upper for marker in BLOCK_MARKERS)


def parse_t56sb21(content: bytes, month: date) -> dict[str, Any]:
    """{rows: [values with code], no_transfer, placeholder_rows} of a month's answer.

    An answer cut short (its table without the 總計 line) fails.
    """

    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise LayoutError("the answer is not UTF-8") from exc
    if _blocked(text):
        raise Blocked("MOPS answered its block page (查詢過於頻繁)")
    total = _TOTAL.findall(text)
    if not total:
        if NO_TRANSFER in text and "<td" not in text.lower():
            return {"rows": [], "no_transfer": True, "placeholder_rows": 0}
        raise LayoutError("no 總計 and no 無持股轉讓之情形")
    if len(total) != 1:
        raise LayoutError(f"{len(total)} 總計 lines")
    head = "|".join(_header_text(cells) for cells in _rows_of(text, "th") if cells)
    if head != T56_HEADERS:
        raise LayoutError("unknown columns")
    rows: list[dict[str, Any]] = []
    placeholders = 0
    for cells in _rows_of(text, "td"):
        if not cells:
            continue
        if len(cells) != T56_CELLS:
            raise LayoutError(f"a row of {len(cells)} cells")
        t = [cell_text(c) for c in cells]
        filed = roc_day(t[1])
        if filed.replace(day=1) != month:
            raise LayoutError(f"filed {filed} is not in {month:%Y-%m}")
        code = t[2]
        if not re.fullmatch(r"\d{4,6}", code):
            raise LayoutError(f"unreadable code {code!r}")
        if not t[4] or not t[5] or not t[6]:
            raise LayoutError(f"a row without 身分, 姓名 or 轉讓方式 ({filed} {code})")
        method_shares = t[7] or None
        if method_shares is not None:
            for part in method_shares.split(" "):
                shares(part)
        values: dict[str, Any] = dict(
            zip(SHARE_FIELDS, (shares(x) for x in (t[8], *t[10:16])))
        )
        period = t[16]
        if period:
            match = _PERIOD.fullmatch(period)
            if not match:
                raise LayoutError(f"unreadable 有效轉讓期間 {period!r}")
            start, end = roc_day(match.group(1)), roc_day(match.group(2))
        else:
            start = end = None
        if t[17] not in ("", "是"):
            raise LayoutError(f"unreadable 是否申報持股未完成轉讓 {t[17]!r}")
        if filed < PLACEHOLDER_BEFORE:
            cells_of_shares = [*(method_shares or "").split(" "), t[8], *t[10:16]]
            if all(re.fullmatch(r"0*", c) for c in cells_of_shares):
                values = dict.fromkeys(SHARE_FIELDS)
                method_shares = None
                placeholders += 1
        insider_type, relation, via_trustee = split_role(t[4])
        rows.append(
            {
                "row_no": len(rows) + 1,
                "code": code,
                "filed_date": filed,
                "role_raw": t[4],
                "insider_type": insider_type,
                "relation": relation,
                "via_trustee": via_trustee,
                "person_name": t[5],
                "transferee": t[9] or None,
                "method_raw": t[6],
                "method_shares_raw": method_shares,
                **values,
                "period_start": start,
                "period_end": end,
                "unfinished_declared": 1 if t[17] == "是" else None,
                "change_note": t[0] or None,
            }
        )
    expected = int(total[0].replace(",", ""))
    if expected != len(rows):
        raise LayoutError(f"總計 {expected} 筆 but {len(rows)} rows")
    return {"rows": rows, "no_transfer": False, "placeholder_rows": placeholders}


# --- the database ---------------------------------------------------------------


def month_end(month: date) -> date:
    following = date(month.year + month.month // 12, month.month % 12 + 1, 1)
    return following - timedelta(days=1)


def barred_in_month(db: Session, month: date) -> dict[tuple[str, str], int]:
    """{(exchange, code): instrument id} of the instruments with a bar in the month."""

    return {
        (exchange, symbol): instrument_id
        for instrument_id, exchange, symbol in db.execute(
            select(Instrument.id, Instrument.exchange, Instrument.symbol)
            .join(MarketBar, MarketBar.instrument_id == Instrument.id)
            .where(
                Instrument.instrument_type.in_(INSTRUMENT_TYPES),
                MarketBar.trading_date >= month,
                MarketBar.trading_date <= month_end(month),
            )
            .distinct()
        )
    }


def match_code(
    barred: dict[tuple[str, str], int], market: str, code: str
) -> tuple[int | None, bool]:
    """(instrument id, from the other board) of a report's code."""

    exchange = MARKETS[market]
    if (exchange, code) in barred:
        return barred[(exchange, code)], False
    other = barred.get((OTHER_EXCHANGE[exchange], code))
    return other, other is not None


NAME_PREFIX = 4


def _name_start(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text or "")).upper()


def same_name_start(cell_rest: str, name: str) -> bool:
    """The report's name (the cell after the code) begins as the instrument's:
    the first ``NAME_PREFIX`` characters (fewer when a name is shorter, never
    fewer than 2) after ``_name_start``."""

    left, right = _name_start(cell_rest), _name_start(name)
    length = min(len(left), len(right), NAME_PREFIX)
    return length >= 2 and left[:length] == right[:length]


def split_code(
    db: Session,
    barred: dict[tuple[str, str], int],
    market: str,
    code: str,
    rest: str,
    listed: dict[str, Any],
) -> str | None:
    """The 4-digit code of a 6-digit one whose name starts with digits (#1191),
    or None (the row stays ``unmatched``).  ``listed``: the report's codes."""

    if len(code) != 6:
        return None
    if db.scalar(select(Instrument.id).where(Instrument.symbol == code).limit(1)):
        return None
    short = code[:4]
    if short in listed:
        return None
    instrument_id, _ = match_code(barred, market, short)
    if instrument_id is None:
        return None
    instrument = db.get(Instrument, instrument_id)
    if instrument is None or not same_name_start(code[4:] + rest, instrument.name):
        return None
    return short


def _unit_run(
    db: Session, feed: str, market: str, period: date, *, create: bool
) -> IngestionRun | None:
    label = f"{period:%Y-%m}"
    key = REQUEST_KEY.format(feed=feed, market=market, period=label)
    run = db.scalar(select(IngestionRun).where(IngestionRun.request_key == key))
    if run is None and create:
        run = IngestionRun(
            run_type=RUN_TYPE,
            source=feed,
            run_date=period,
            status="running",
            request_key=key,
            data_as_of=label,
            metadata_json={"market": market},
        )
        db.add(run)
        db.flush()
    return run


def _sync(
    db: Session,
    existing: dict[Any, Any],
    wanted: dict[Any, dict[str, Any]],
    make: Callable[[dict[str, Any]], Any],
) -> Counter[str]:
    """Make the unit's rows ``wanted``: insert, update, delete; the counts."""

    counts: Counter[str] = Counter()
    for key, fields in wanted.items():
        row = existing.get(key)
        if row is None:
            db.add(make(fields))
            counts["inserted"] += 1
        elif any(getattr(row, name) != value for name, value in fields.items()):
            for name, value in fields.items():
                setattr(row, name, value)
            counts["updated"] += 1
        else:
            counts["unchanged"] += 1
    for key, row in existing.items():
        if key not in wanted:
            db.delete(row)
            counts["removed"] += 1
    return counts


def write_monthly(
    db: Session,
    feed: Feed,
    market: str,
    month: date,
    parsed: dict[str, Any],
    raw: RawPayload,
) -> dict[str, Any]:
    model = feed.table
    barred = barred_in_month(db, month)
    rows = db.scalars(
        select(model).where(model.period_month == month, model.source == feed.source)
    ).all()
    existing = {row.instrument_id: row for row in rows if row.market == market}
    other_board = {row.instrument_id for row in rows if row.market != market}
    wanted: dict[int, dict[str, Any]] = {}
    unmatched: list[str] = []
    duplicate: list[str] = []
    split: list[str] = []
    cross = 0
    rests = parsed.get("six_digit_rests", {})
    for code, values in parsed["rows"].items():
        instrument_id, crossed = match_code(barred, market, code)
        short = None
        if instrument_id is None and code in rests:
            short = split_code(db, barred, market, code, rests[code], parsed["rows"])
            if short is not None:
                instrument_id, crossed = match_code(barred, market, short)
        if instrument_id is None:
            unmatched.append(code)
            continue
        if instrument_id in other_board or instrument_id in wanted:
            # The other board's report already has this company this month.
            duplicate.append(code)
            continue
        if short is not None:
            split.append(short)
        cross += crossed
        wanted[instrument_id] = {
            **values,
            "instrument_id": instrument_id,
            "period_month": month,
            "market": market,
            "source": feed.source,
            "data_as_of": parsed["data_as_of"],
            "raw_payload_id": raw.id,
            "collected_at": raw.collected_at,
        }
    counts = _sync(db, existing, wanted, lambda fields: model(**fields))
    return {
        "rows": len(parsed["rows"]),
        "written": len(wanted),
        **{k: counts[k] for k in ("inserted", "updated", "removed", "unchanged")},
        "unmatched": len(unmatched),
        "unmatched_codes": sorted(unmatched)[:MAX_LISTED],
        "cross_market": cross,
        "duplicate": len(duplicate),
        "duplicate_codes": sorted(duplicate)[:MAX_LISTED],
        "code_split_rows": len(split),
        "code_split_codes": sorted(split)[:MAX_LISTED],
        "encoding": parsed["encoding"],
        "data_as_of": parsed["data_as_of"].isoformat(),
        "names_replaced": parsed["names_replaced"],
        "repaired_rows": parsed["repaired_rows"],
    }


def write_shortfall(
    db: Session,
    feed: Feed,
    market: str,
    month: date,
    parsed: dict[str, Any],
    raw: RawPayload,
) -> dict[str, Any]:
    """The report's rows of the market and month become the file's, one a code;
    a code without an instrument is kept with ``instrument_id`` NULL."""

    model = feed.table
    existing = {
        row.symbol: row
        for row in db.scalars(
            select(model).where(
                model.period_month == month,
                model.source == feed.source,
                model.market == market,
            )
        )
    }
    barred = barred_in_month(db, month)
    blank = dict.fromkeys(
        (*IRB100_COLUMNS, "notified", "consecutive_months", "consecutive_over_year")
    )
    wanted: dict[str, dict[str, Any]] = {}
    unmatched: list[str] = []
    split: list[str] = []
    cross = 0
    rests = parsed.get("six_digit_rests", {})
    for code, values in parsed["rows"].items():
        symbol, name = code, values.get("name")
        instrument_id, crossed = match_code(barred, market, code)
        if instrument_id is None and code in rests:
            short = split_code(db, barred, market, code, rests[code], parsed["rows"])
            if short is not None:
                instrument_id, crossed = match_code(barred, market, short)
                symbol, name = short, (code[4:] + rests[code]).strip()
                split.append(short)
        if instrument_id is None:
            unmatched.append(code)
        cross += crossed
        wanted[symbol] = {
            **blank,
            **values,
            "name": name,
            "consecutive_3m": True if feed.name == "irb210" else None,
            "instrument_id": instrument_id,
            "symbol": symbol,
            "period_month": month,
            "market": market,
            "source": feed.source,
            "data_as_of": parsed["data_as_of"],
            "raw_payload_id": raw.id,
            "collected_at": raw.collected_at,
        }
    counts = _sync(db, existing, wanted, lambda fields: model(**fields))
    return {
        "rows": len(parsed["rows"]),
        "written": len(wanted),
        "empty": not parsed["rows"],
        **{k: counts[k] for k in ("inserted", "updated", "removed", "unchanged")},
        "unmatched": len(unmatched),
        "unmatched_codes": sorted(unmatched)[:MAX_LISTED],
        "cross_market": cross,
        "code_split_rows": len(split),
        "code_split_codes": sorted(split)[:MAX_LISTED],
        "encoding": parsed["encoding"],
        "data_as_of": parsed["data_as_of"].isoformat(),
        "names_replaced": parsed["names_replaced"],
        "repaired_rows": parsed["repaired_rows"],
        "unclosed_rows": parsed["unclosed_rows"],
        "note_rows": parsed["note_rows"],
        "tagged_data_day": parsed["tagged_data_day"],
    }


def write_declarations(
    db: Session,
    feed: Feed,
    market: str,
    month: date,
    parsed: dict[str, Any],
    raw: RawPayload,
) -> dict[str, Any]:
    """The month's rows of the market become the answer's (the rows of an
    earlier answer, a #1133 year's too, are replaced)."""

    model = feed.table
    existing = {
        (row.raw_payload_id, row.row_no): row
        for row in db.scalars(
            select(model).where(
                model.source == feed.source,
                model.market == market,
                model.filed_date >= month,
                model.filed_date <= month_end(month),
            )
        )
    }
    barred = barred_in_month(db, month)
    wanted: dict[tuple[int, int], dict[str, Any]] = {}
    unmatched: Counter[str] = Counter()
    cross = 0
    for values in parsed["rows"]:
        values = dict(values)
        code = values.pop("code")
        instrument_id, crossed = match_code(barred, market, code)
        if instrument_id is None:
            unmatched[code] += 1
            continue
        cross += crossed
        wanted[(raw.id, values["row_no"])] = {
            **values,
            "instrument_id": instrument_id,
            "market": market,
            "source": feed.source,
            "data_as_of": values["filed_date"],
            "raw_payload_id": raw.id,
            "collected_at": raw.collected_at,
        }
    counts = _sync(db, existing, wanted, lambda fields: model(**fields))
    return {
        "rows": len(parsed["rows"]),
        "written": len(wanted),
        **{k: counts[k] for k in ("inserted", "updated", "removed", "unchanged")},
        "unmatched": sum(unmatched.values()),
        "unmatched_codes": sorted(unmatched)[:MAX_LISTED],
        "cross_market": cross,
        "no_transfer": parsed["no_transfer"],
        "placeholder_rows": parsed["placeholder_rows"],
    }


# --- the run --------------------------------------------------------------------


def periods(start: date, end: date) -> list[date]:
    result, month = [], start.replace(day=1)
    while month <= end:
        result.append(month)
        month = date(month.year + month.month // 12, month.month % 12 + 1, 1)
    return result


def published(feed: Feed, period: date) -> bool:
    if feed.declarations:
        return period >= T56SB21_FIRST_MONTH
    return period >= IRB_FIRST_MONTH


def _taipei_day(moment: datetime) -> date:
    aware = moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    return aware.astimezone(TAIPEI).date()


def _done(feed: Feed, run: IngestionRun, period: date) -> bool:
    """A success not to ask again: a report's month, or a month of filings
    asked after it ended."""

    if run.status != "success":
        return False
    if not feed.declarations:
        return True
    asked = (run.metadata_json or {}).get("asked_on")
    return bool(asked) and date.fromisoformat(asked) > month_end(period)


def _empty_counts() -> dict[str, Any]:
    return {
        "units": 0,
        "not_published": 0,
        "done_before": 0,
        "requested": 0,
        "retries": 0,
        "reapplied": 0,
        "not_answered": 0,
        "success": 0,
        "failed": 0,
        "failed_units": [],
        "rows": 0,
        "written": 0,
        "inserted": 0,
        "updated": 0,
        "removed": 0,
        "unchanged": 0,
        "unmatched": 0,
        "cross_market": 0,
        "duplicate": 0,
        "code_split_rows": 0,
        "placeholder_rows": 0,
        "repaired_rows": 0,
        "unclosed_rows": 0,
        "note_rows": 0,
        "tagged_data_day": 0,
        "no_transfer": 0,
        "empty": 0,
        "blocked": None,
    }


class _Pacer:
    """Keeps requests to one host ``REQUEST_INTERVAL_SECONDS`` apart and out of
    the quiet hours."""

    def __init__(
        self,
        now: Callable[[], datetime],
        sleep: Callable[[float], None],
        monotonic: Callable[[], float],
    ) -> None:
        self.now, self.sleep, self.monotonic = now, sleep, monotonic
        self.last: dict[str, float] = {}

    def before(self, host: str) -> None:
        while (wait := seconds_to_wait(self.now())) > 0:
            self.sleep(wait)
        previous = self.last.get(host)
        if previous is not None:
            gap = self.monotonic() - previous
            if gap < REQUEST_INTERVAL_SECONDS:
                self.sleep(REQUEST_INTERVAL_SECONDS - gap)
        self.last[host] = self.monotonic()


def backfill(
    db: Session,
    start: date,
    end: date,
    *,
    feeds: list[str] | None = None,
    markets: list[str] | None = None,
    reapply: bool = False,
    fetch: Callable[..., tuple[Answer, int]] = fetch_official,
    now: Callable[[], datetime] = utcnow,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    if end < start:
        raise ValueError("--end is before --start")
    names = feeds or list(FEEDS)
    unknown = [name for name in names if name not in FEEDS]
    if unknown:
        raise ValueError(f"unknown feeds {unknown}; known: {list(FEEDS)}")
    boards = markets or list(MARKETS)
    if any(market not in MARKETS for market in boards):
        raise ValueError(f"unknown markets {boards}; known: {list(MARKETS)}")
    for name in names:
        table = FEEDS[name].table.__tablename__
        if not inspect(db.get_bind()).has_table(table):
            raise ValueError(f"{table} is missing: run init-db first")
    started = monotonic()
    pacer = _Pacer(now, sleep, monotonic)
    result = {name: _empty_counts() for name in names}
    requests = 0
    failures_in_a_row: Counter[str] = Counter()
    aborted = None
    for name in names:
        feed = FEEDS[name]
        counts = result[name]
        for period in periods(start, end):
            for market in boards:
                if aborted or counts["blocked"]:
                    break
                counts["units"] += 1
                if not published(feed, period):
                    counts["not_published"] += 1
                    continue
                run = _unit_run(db, name, market, period, create=not reapply)
                if run is None:
                    counts["not_answered"] += 1
                    continue
                if not reapply and _done(feed, run, period):
                    counts["done_before"] += 1
                    continue
                stored = (run.metadata_json or {}).get("raw_payload_id")
                if reapply and stored is None:
                    counts["not_answered"] += 1
                    continue
                method, url, form = request_of(name, market, period)
                host = re.sub(r"^https://([^/]+)/.*$", r"\1", url)
                raw: RawPayload | None = None
                asked_on = None
                try:
                    if not reapply:
                        pacer.before(host)
                        requests += 1
                        counts["requested"] += 1
                        try:
                            answer, retries = fetch(method, url, form, sleep=sleep)
                        except Exception as exc:  # the source's, never a crash
                            failures_in_a_row[host] += 1
                            raise OfficialDataError(f"request failed: {exc}") from exc
                        counts["retries"] += retries
                        if answer.status == 404 and feed.declarations:
                            # The MOPS ajax endpoint is not a file that comes
                            # later: a 404 means it moved, a failed request.
                            failures_in_a_row[host] += 1
                            raise OfficialDataError(
                                f"official endpoint answered 404: {url}"
                            )
                        failures_in_a_row[host] = 0
                        if answer.status == 404:
                            counts["not_published"] += 1
                            run.status = "not_published"
                            run.error = None
                            run.finished_at = utcnow()
                            run.metadata_json = {
                                **(run.metadata_json or {}),
                                "status_code": 404,
                                "asked_on": _taipei_day(now()).isoformat(),
                            }
                            db.commit()
                            continue
                        asked_on = _taipei_day(now()).isoformat()
                        captured = sources.capture_payload(
                            feed.raw_source,
                            raw_endpoint(url, form),
                            raw_document(method, url, form, answer),
                            period.isoformat(),
                        )
                        raw = pipeline._upsert_raw_payload(db, run, captured)
                        content = answer.content
                    else:
                        counts["reapplied"] += 1
                        raw = db.get(RawPayload, stored)
                        if raw is None:
                            raise OfficialDataError(
                                "the stored unit has no raw payload"
                            )
                        asked_on = (run.metadata_json or {}).get("asked_on")
                        content = answer_bytes(read_raw(raw))
                    if feed.declarations:
                        parsed = parse_t56sb21(content, period)
                        written = write_declarations(
                            db, feed, market, period, parsed, raw
                        )
                    elif feed.shortfall:
                        parsed = parse_shortfall(name, content, period)
                        written = write_shortfall(db, feed, market, period, parsed, raw)
                    else:
                        parsed = parse_irb(name, content, period)
                        written = write_monthly(db, feed, market, period, parsed, raw)
                except OfficialDataError as exc:
                    # Parsing fails before any row is written; the capture is kept.
                    run.status = "failed"
                    run.error = str(exc)
                    run.finished_at = utcnow()
                    metadata = {**(run.metadata_json or {}), "error": str(exc)}
                    if raw is not None:
                        metadata["raw_payload_id"] = raw.id
                    if asked_on:
                        metadata["asked_on"] = asked_on
                    run.metadata_json = metadata
                    db.commit()
                    counts["failed"] += 1
                    if len(counts["failed_units"]) < MAX_LISTED:
                        counts["failed_units"].append(
                            {
                                "market": market,
                                "period": run.data_as_of,
                                "error": str(exc),
                            }
                        )
                    if isinstance(exc, Blocked):
                        counts["blocked"] = str(exc)
                    if failures_in_a_row[host] >= ABORT_AFTER_FAILURES:
                        aborted = (
                            f"{ABORT_AFTER_FAILURES} failed requests in a row to {host}"
                        )
                    continue
                run.status = "success"
                run.error = None
                run.records = written["written"]
                run.finished_at = utcnow()
                run.metadata_json = {
                    "market": market,
                    "raw_payload_id": raw.id,
                    "source": feed.source,
                    "asked_on": asked_on,
                    **written,
                }
                db.commit()
                counts["success"] += 1
                for key in (
                    "rows",
                    "written",
                    "inserted",
                    "updated",
                    "removed",
                    "unchanged",
                    "unmatched",
                    "cross_market",
                    "duplicate",
                    "code_split_rows",
                    "placeholder_rows",
                    "repaired_rows",
                    "unclosed_rows",
                    "note_rows",
                ):
                    counts[key] += written.get(key, 0)
                counts["no_transfer"] += int(written.get("no_transfer", False))
                counts["tagged_data_day"] += int(written.get("tagged_data_day", False))
                counts["empty"] += int(written.get("empty", False))
    for counts in result.values():
        counts["changed"] = counts["inserted"] + counts["updated"] + counts["removed"]
    failed = sum(counts["failed"] for counts in result.values())
    return {
        "status": "partial" if failed or aborted else "success",
        "start": start.isoformat(),
        "end": end.isoformat(),
        "requests": requests,
        "aborted": aborted,
        "changed": sum(counts["changed"] for counts in result.values()),
        "feeds": result,
        "duration_seconds": round(monotonic() - started, 1),
    }


def _month(text: str) -> date:
    return (
        date.fromisoformat(f"{text}-01") if len(text) == 7 else date.fromisoformat(text)
    )


def run_insider_backfill(
    start: str,
    end: str,
    *,
    feeds: list[str] | None = None,
    markets: list[str] | None = None,
    reapply: bool = False,
) -> dict[str, Any]:
    from app.db import SessionLocal

    try:
        first, last = _month(start), _month(end)
    except ValueError as exc:
        return {"status": "failed", "error": str(exc)}
    with SessionLocal() as db:
        try:
            return backfill(
                db, first, last, feeds=feeds, markets=markets, reapply=reapply
            )
        except ValueError as exc:
            db.rollback()
            return {"status": "failed", "error": str(exc)}
