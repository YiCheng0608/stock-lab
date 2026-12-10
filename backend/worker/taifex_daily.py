"""TAIFEX daily futures and options of the research database (Issue #1333).

One ``taifex-daily backfill`` command, five feeds (#1315 decision 7452077903,
draft 1 of question 7452054744; the user widened the TAIFEX downloads in #1
7467691826, research database only, nothing published):

- ``futures``: ``futDataDown``, the year file (``down_type=2``, a zip of one CSV,
  ``FUTURES_FIRST_YEAR`` on) of every year before the current one, and one
  month (``down_type=1``, ``commodity_id=all``) of the current year, into
  ``stock_futures_daily``: the regular-session rows of the stock and ETF
  futures (``is_stock_futures``) summed to one row a contract and session.
- ``options``: ``optDataDown``, the same way (``OPTIONS_FIRST_YEAR`` on; a year
  zip may hold one CSV a month), into ``option_daily_summary``: every product's
  call and put volume and open interest of the regular session.
- ``large-trader-futures``/``large-trader-options``: ``dlLargeTraderFutDown``/
  ``dlLargeTraderOptDown``, one calendar quarter a request from
  ``LARGE_TRADER_FIRST_DATE``: only the product names are read (the contract
  map); the raw stays for the 大額交易人 positions of a later Issue, 0 requests.
- ``lists``: the OpenAPI ``SSFLists`` and ``SSOLists`` (2 requests, once).

A year whose months were stored one by one (the current year, once it is over)
keeps its months: the year file is not asked for it.

Every answer is kept as it came (``raw_payloads``, raw source ``taifex_web``; a
zip as ``.zip``, a CSV as ``.csv``; the lists as JSON under ``taifex``).  A CSV
is cp950 with a header row; its columns are read by name: an unknown or
repeated name, a missing required one, a row of another length, a date that
does not read or falls outside the asked range, or an unknown session, call/put or month
fails the unit and nothing of it is written (``LayoutError``).  The after-hours
rows (``交易時段=盤後``) and the spreads (``202301/202302``) are never summed.
Three layouts are let through, each as narrowly as it was seen (#1375): a
futures spread row one cell short is skipped (2016); under a futures header
ending in ``價差對單式委託成交量`` a single-month row may lack that last cell
(2017); an options header may end in one empty name, dropped (2025 and the 2026
months, whose rows then end in a blank cell or in ``契約到期日``).
A weekly is ``YYYYMMWn`` or, from 2025, the Friday ``YYYYMMFn``.

Each feed and unit is one ``ingestion_runs`` row (``RUN_TYPE``, request key
``taifex_daily:<feed>:<unit>``).  A unit ``success`` to its natural end is not
asked again; ``reapply`` rereads the stored raw, 0 requests.  One commit a unit,
so a stopped run resumes.  After the feeds every run rebuilds
``taifex_contracts`` and the rows' ``instrument_id`` from what is stored
(``resolve``, 0 requests), so a second run changes nothing.

Requests: ``REQUEST_INTERVAL_SECONDS`` apart on a host, none in the quiet times
of ``sbl_daytrade_backfill.quiet_wait_seconds`` (the run waits);
``ABORT_AFTER_FAILURES`` failed requests in a row stop it.  Only on the
research database (``quarterly_xbrl.research_refusal``), holding maintenance
mode (``worker.cli``).
"""

from __future__ import annotations

import base64
import calendar
import csv
import hashlib
import io
import json
import re
import sys
import time
import zipfile
import zlib
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

from sqlalchemy import func, inspect, select, update
from sqlalchemy.orm import Session

from app.clock import utcnow
from app.models import (
    IngestionRun,
    Instrument,
    MarketBar,
    OptionDailySummary,
    RawPayload,
    StockFuturesDaily,
    TaifexContract,
)
from app.raw_paths import payload_file, read_raw_file
from worker import pipeline, sources, t05st02_raw
from worker.fund_holdings import INSTRUMENT_TYPES, SLACK_DAYS, Matcher
from worker.quarterly_xbrl import research_refusal
from worker.sbl_daytrade_backfill import _taipei, quiet_wait_seconds
from worker.sources import OfficialDataError

SITE = "https://www.taifex.com.tw/cht/3/"
FUTURES_ENDPOINT = SITE + "futDataDown"
OPTIONS_ENDPOINT = SITE + "optDataDown"
LARGE_TRADER_FUTURES_ENDPOINT = SITE + "dlLargeTraderFutDown"
LARGE_TRADER_OPTIONS_ENDPOINT = SITE + "dlLargeTraderOptDown"
SSF_LIST = "https://openapi.taifex.com.tw/v1/SSFLists"
SSO_LIST = "https://openapi.taifex.com.tw/v1/SSOLists"
# docs/DATA_SOURCES.md 各來源最早可得: the year drop-downs (1998～, 2001～) and
# the first 大額交易人 day.
FUTURES_FIRST_YEAR = 1998
OPTIONS_FIRST_YEAR = 2001
LARGE_TRADER_FIRST_DATE = date(2004, 7, 1)

RAW_SOURCE = "taifex_web"
LIST_RAW_SOURCE = "taifex"
ROW_SOURCE = "taifex_web"
RUN_TYPE = "taifex_daily_unit"
REQUEST_KEY = "taifex_daily:{feed}:{unit}"
ENCODING = "cp950"
REQUEST_INTERVAL_SECONDS = 3.5
ABORT_AFTER_FAILURES = 5
LAYOUT_STOP_AFTER = 5
MAX_LISTED = 300
PROGRESS_EVERY = 10
TIMEOUT_SECONDS = 120.0

REGULAR, AFTER_HOURS = "一般", "盤後"
CALL, PUT = "買權", "賣權"

# The futures columns, read by name (16 to 1998..2015, 17 in 2016, 19 later).
FUTURES_REQUIRED = (
    "交易日期",
    "契約",
    "到期月份(週別)",
    "開盤價",
    "最高價",
    "最低價",
    "收盤價",
    "成交量",
    "結算價",
    "未沖銷契約數",
)
FUTURES_COLUMNS = frozenset(
    FUTURES_REQUIRED
    + (
        "漲跌價",
        "漲跌%",
        "最後最佳買價",
        "最後最佳賣價",
        "歷史最高價",
        "歷史最低價",
        "是否因訊息面暫停交易",
        "交易時段",
        "價差對單式委託成交量",
    )
)
# The 2017 year file leaves this last cell out of its single-month rows.
SPREAD_VOLUME = "價差對單式委託成交量"
# The options columns (16 to 2010, 17 in 2016, 20 in 2023, 21 in the 2026
# months with 契約到期日; from 2025 the header ends in an empty name).
OPTIONS_REQUIRED = (
    "交易日期",
    "契約",
    "到期月份(週別)",
    "履約價",
    "買賣權",
    "成交量",
    "未沖銷契約數",
)
OPTIONS_COLUMNS = frozenset(
    OPTIONS_REQUIRED
    + (
        "開盤價",
        "最高價",
        "最低價",
        "收盤價",
        "結算價",
        "最後最佳買價",
        "最後最佳賣價",
        "歷史最高價",
        "歷史最低價",
        "是否因訊息面暫停交易",
        "交易時段",
        "漲跌價",
        "漲跌%",
        "契約到期日",  # 2026 months; read past, not kept
    )
)
LARGE_TRADER_FUTURES_FIELDS = (
    "日期",
    "商品(契約)",
    "商品名稱(契約名稱)",
    "到期月份(週別)",
    "交易人類別",
    "前五大交易人買方",
    "前五大交易人賣方",
    "前十大交易人買方",
    "前十大交易人賣方",
    "全市場未沖銷部位數",
)
LARGE_TRADER_OPTIONS_FIELDS = (
    "日期",
    "商品(契約)",
    "商品名稱(契約名稱)",
    "買賣權",
    "到期月份(週別)",
    "交易人類別",
    "前五大交易人買方",
    "前五大交易人賣方",
    "前十大交易人買方",
    "前十大交易人賣方",
    "全市場未沖銷部位數",
)

# A stock (or ETF) futures code: the underlying's two letters, then ``F`` or the
# digit of an adjusted contract (``CDF``, ``CD1``); an option code: the two
# letters, then ``O`` or the letter of an adjusted contract (``CDO``, ``CDA``).
_STOCK_FUTURES = re.compile(r"[A-Z]{2}[F1-9]")
_STOCK_OPTION = re.compile(r"[A-Z]{2}[A-Z]")
# TAIFEX products of that shape that are not on a stock: indexes, rates, bonds,
# commodities, currencies (#1315: SXF is the PHLX semiconductor index futures).
# A 大額交易人 file lists them by the whole code (a stock one by its two
# letters); ``resolve`` also treats such a code as an index product.
NON_STOCK_FUTURES = frozenset(
    {
        "XIF", "GTF", "MSF", "TJF", "BTF", "SOF", "SHF", "UDF", "SPF", "UNF",
        "SXF", "XJF", "XEF", "XAF", "XBF", "RHF", "RTF", "BRF", "TGF", "GDF",
        "CPF", "GBF", "ZEF", "ZFF", "TMF",
    }
)  # fmt: skip
NON_STOCK_OPTIONS = frozenset(
    {"TXO", "TEO", "TFO", "GTO", "MSO", "XIO", "TGO", "RHO", "RTO"}
)
# 2-letter 大額交易人 codes that are index futures, not a stock's letters.
INDEX_LARGE_TRADER_CODES = frozenset({"TX", "TE", "TF"})

_DAY = re.compile(r"(\d{4})/(\d{1,2})/(\d{1,2})")
_MONTH = re.compile(r"\d{6}")
_WEEK = re.compile(r"\d{6}W\d")
# The daily files' weeklies: Wednesday ``W``, and from 2025 Friday ``F``
# (#1375); ``_WEEK`` stays the 大額交易人 one (large_traders, #1336).
_DAILY_WEEK = re.compile(r"\d{6}[WF]\d")
_INTEGER = re.compile(r"\d+")
_DECIMAL = re.compile(r"-?\d+(?:\.\d+)?")


# What reading a CSV can raise: a cell not cp950, a broken quote, or a year
# file's zip member broken in the middle (CRC, deflate stream, truncated).
READ_ERRORS = (UnicodeDecodeError, csv.Error, zipfile.BadZipFile, zlib.error, EOFError)


class LayoutError(OfficialDataError):
    """The unit's answer is not one this reads; nothing of the unit is written."""


class Refused(ValueError):
    """The command's arguments or database do not allow the run."""


def is_stock_futures(contract: str) -> bool:
    return bool(_STOCK_FUTURES.fullmatch(contract)) and (
        contract not in NON_STOCK_FUTURES
    )


def is_stock_option(product: str) -> bool:
    return bool(_STOCK_OPTION.fullmatch(product)) and (product not in NON_STOCK_OPTIONS)


# --- units ----------------------------------------------------------------------


@dataclass(frozen=True)
class Unit:
    feed: str
    label: str  # 2010, 2026-03, 2004Q3 or lists
    start: date
    end: date  # the asked end: the natural end, or yesterday
    natural_end: date

    @property
    def key(self) -> str:
        return REQUEST_KEY.format(feed=self.feed, unit=self.label)

    @property
    def is_year(self) -> bool:
        return len(self.label) == 4

    @property
    def form(self) -> dict[str, str]:
        if self.feed in {"futures", "options"}:
            if self.is_year:
                return {"down_type": "2", "his_year": self.label}
            return {
                "down_type": "1",
                "commodity_id": "all",
                "commodity_id2": "",
                "queryStartDate": f"{self.start:%Y/%m/%d}",
                "queryEndDate": f"{self.end:%Y/%m/%d}",
            }
        return {
            "queryStartDate": f"{self.start:%Y/%m/%d}",
            "queryEndDate": f"{self.end:%Y/%m/%d}",
        }

    @property
    def url(self) -> str:
        return {
            "futures": FUTURES_ENDPOINT,
            "options": OPTIONS_ENDPOINT,
            "large-trader-futures": LARGE_TRADER_FUTURES_ENDPOINT,
            "large-trader-options": LARGE_TRADER_OPTIONS_ENDPOINT,
        }[self.feed]

    @property
    def endpoint(self) -> str:
        """The raw endpoint: the URL with the form, so each unit's capture is named."""

        return self.url + "?" + "&".join(f"{k}={v}" for k, v in self.form.items())


FEEDS = ("lists", "futures", "options", "large-trader-futures", "large-trader-options")
FIRST_DATES = {
    "lists": None,
    "futures": date(FUTURES_FIRST_YEAR, 1, 1),
    "options": date(OPTIONS_FIRST_YEAR, 1, 1),
    "large-trader-futures": LARGE_TRADER_FIRST_DATE,
    "large-trader-options": LARGE_TRADER_FIRST_DATE,
}


def parse_month(text: str) -> date:
    """``YYYY-MM`` to the month's first day."""

    match = re.fullmatch(r"(\d{4})-(\d{2})", text or "")
    if not match or not 1 <= int(match.group(2)) <= 12:
        raise Refused(f"{text!r} is not a month YYYY-MM")
    return date(int(match.group(1)), int(match.group(2)), 1)


def month_end(first: date) -> date:
    return first.replace(day=calendar.monthrange(first.year, first.month)[1])


def _months(start: date, end: date) -> Iterator[date]:
    at = start.replace(day=1)
    while at <= end:
        yield at
        at = month_end(at) + timedelta(days=1)


def _monthly_years(db: Session, feed: str) -> set[int]:
    """Years of ``feed`` with a month stored as a unit of its own."""

    out = set()
    for key in db.scalars(
        select(IngestionRun.request_key).where(
            IngestionRun.run_type == RUN_TYPE,
            IngestionRun.request_key.like(f"taifex_daily:{feed}:____-__"),
        )
    ):
        out.add(int(key.rsplit(":", 1)[1][:4]))
    return out


def plan_units(
    db: Session, feed: str, first: date, last: date, yesterday: date
) -> list[Unit]:
    """The feed's units overlapping the months ``first``..``last``."""

    if feed == "lists":
        return [Unit("lists", "lists", yesterday, yesterday, yesterday)]
    begin = FIRST_DATES[feed]
    last_day = min(month_end(last), yesterday)
    first = max(first, begin)
    if last_day < first:
        return []
    units = []
    if feed in {"futures", "options"}:
        monthly = _monthly_years(db, feed)
        for year in range(first.year, last_day.year + 1):
            if year < yesterday.year and year not in monthly:
                end = date(year, 12, 31)
                units.append(Unit(feed, str(year), date(year, 1, 1), end, end))
                continue
            for month in _months(max(first, date(year, 1, 1)), last_day):
                if month.year != year:
                    break
                end = month_end(month)
                units.append(
                    Unit(feed, f"{month:%Y-%m}", month, min(end, yesterday), end)
                )
        return units
    quarter = date(first.year, (first.month - 1) // 3 * 3 + 1, 1)
    while quarter <= last_day:
        end = month_end(date(quarter.year, quarter.month + 2, 1))
        start = max(quarter, begin)
        label = f"{quarter.year}Q{(quarter.month - 1) // 3 + 1}"
        units.append(Unit(feed, label, start, min(end, yesterday), end))
        quarter = end + timedelta(days=1)
    return units


# --- reading the CSV --------------------------------------------------------------


def _day(cell: str, unit: Unit) -> date:
    match = _DAY.fullmatch(cell.strip())
    try:
        day = date(*(int(part) for part in match.groups())) if match else None
    except ValueError:
        day = None
    if day is None:
        raise LayoutError(f"unreadable date {cell!r}")
    if not unit.start <= day <= unit.end:
        raise LayoutError(f"{day} is outside {unit.start}..{unit.end}")
    return day


def _count(cell: str) -> int | None:
    """A whole non-negative number; ``-`` or blank is None."""

    text = cell.strip().replace(",", "")
    if text in {"", "-"}:
        return None
    if not _INTEGER.fullmatch(text):
        raise LayoutError(f"unreadable count {cell!r}")
    return int(text)


def _price(cell: str) -> float | None:
    """A price; ``-``, blank or 0 (no trade in the old files) is None."""

    text = cell.strip().replace(",", "")
    if text in {"", "-"}:
        return None
    if not _DECIMAL.fullmatch(text):
        raise LayoutError(f"unreadable price {cell!r}")
    value = float(text)
    return value if value > 0 else None


def _texts(data: bytes, unit: Unit) -> Iterator[tuple[str, io.TextIOBase]]:
    """(name, text) of each CSV of the answer: a year file's zip members, or the CSV."""

    head = data[:512].lstrip()
    if head[:1] == b"<":
        raise LayoutError("answered an HTML page, not the data")
    if unit.is_year and unit.feed in {"futures", "options"}:
        if not data.startswith(b"PK"):
            raise LayoutError("the year file is not a zip")
        try:
            archive = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile as exc:
            raise LayoutError(f"the year file is not a whole zip: {exc}") from exc
        names = sorted(archive.namelist())
        if not names or any(not name.lower().endswith(".csv") for name in names):
            raise LayoutError(f"the year file holds {names[:5]}, not CSV files")
        for name in names:
            with archive.open(name) as member:
                yield name, io.TextIOWrapper(member, encoding=ENCODING, newline="")
        return
    if data.startswith(b"PK"):
        raise LayoutError("a month answered a zip")
    yield "csv", io.TextIOWrapper(io.BytesIO(data), encoding=ENCODING, newline="")


def _rows(
    text: io.TextIOBase,
    columns: frozenset[str],
    required: tuple[str, ...],
    *,
    exact: tuple[str, ...] | None = None,
    notes: list[str] | None = None,
    trailing_empty: bool = False,
) -> Iterator[tuple[tuple[str, ...], list[str]]]:
    """(header, row) of one CSV, the header checked; rows as the reader gives them.

    With ``trailing_empty`` (the options files from 2025), one empty name at the
    header's end is dropped; any other empty name is unknown.  With ``notes`` (the 大額交易人 files), one-cell rows after the data are the
    file's notes, collected there; a data row after them fails.
    """

    reader = csv.reader(text)
    try:
        header = tuple(cell.strip() for cell in next(reader, []))
    except READ_ERRORS as exc:
        raise LayoutError(f"the header does not read: {exc}") from exc
    if header and header[0].startswith("﻿"):
        header = (header[0][1:],) + header[1:]
    if trailing_empty and header and header[-1] == "":
        header = header[:-1]
    if exact is not None:
        if header != exact:
            raise LayoutError(f"unknown columns {list(header)[:12]}")
    else:
        unknown = [name for name in header if name not in columns]
        missing = [name for name in required if name not in header]
        if unknown or missing or len(set(header)) != len(header):
            raise LayoutError(
                f"unknown columns {list(header)[:21]}"
                f" (unknown {unknown}, missing {missing})"
            )
    try:
        for row in reader:
            if not row or (len(row) == 1 and row[0].strip() in {"", "\x1a"}):
                continue  # a blank line, or the DOS end-of-file mark
            if notes is not None and len(row) == 1:
                notes.append(row[0].strip())
                continue
            if notes:
                raise LayoutError(f"a row after the notes: {row[:4]}")
            yield header, row
    except READ_ERRORS as exc:
        raise LayoutError(f"a row does not read: {exc}") from exc


def _cells(header: tuple[str, ...], row: list[str], *, spread_short: bool):
    """The row by column name; None for a spread row one cell short (skipped).

    With ``spread_short`` (futures), a row one cell short is a spread row
    skipped (2016), or under a header ending in ``價差對單式委託成交量`` any
    other row, that cell left blank (2017).
    """

    width = len(header)
    if len(row) == width + 1 and not row[-1].strip():
        row = row[:-1]
    if len(row) == width - 1 and spread_short:
        month = row[header.index("到期月份(週別)")]
        if "/" in month:
            return None
        if header[-1] == SPREAD_VOLUME:
            row = [*row, ""]
    if len(row) != width:
        raise LayoutError(f"a row of {len(row)} cells under {width} columns: {row[:4]}")
    return dict(zip(header, row))


def _session(cells: dict[str, str]) -> str:
    session = cells.get("交易時段", REGULAR).strip() or REGULAR
    if session not in {REGULAR, AFTER_HOURS}:
        raise LayoutError(f"unknown session {session!r}")
    return session


def _month_kind(cell: str) -> str:
    """``month``, ``week`` or ``spread``; LayoutError for anything else."""

    text = cell.strip()
    if _MONTH.fullmatch(text):
        return "month"
    if _DAILY_WEEK.fullmatch(text):
        return "week"
    parts = text.split("/")
    if len(parts) == 2 and all(
        _MONTH.fullmatch(p.strip()) or _WEEK.fullmatch(p.strip()) for p in parts
    ):
        return "spread"
    raise LayoutError(f"unknown 到期月份(週別) {cell!r}")


def _add(total: int | None, value: int | None) -> int | None:
    if value is None:
        return total
    return value if total is None else total + value


@dataclass
class Parsed:
    # (trade_date, code) -> the row's values
    rows: dict[tuple[date, str], dict[str, Any]] = field(default_factory=dict)
    members: list[dict[str, Any]] = field(default_factory=list)
    counts: Counter = field(default_factory=Counter)
    # code -> {name: [first, last]} (大額交易人 files)
    names: dict[str, dict[str, list[str]]] = field(default_factory=dict)
    other_codes: Counter = field(default_factory=Counter)
    no_near_month: list[str] = field(default_factory=list)


def parse_futures(data: bytes, unit: Unit) -> Parsed:
    """The stock futures rows of a ``futDataDown`` answer (see the module doc)."""

    parsed = Parsed()
    groups: dict[tuple[date, str], list[tuple[str, str, dict[str, str]]]] = defaultdict(
        list
    )
    for name, text in _texts(data, unit):
        rows = 0
        header: tuple[str, ...] = ()
        for header, row in _rows(text, FUTURES_COLUMNS, FUTURES_REQUIRED):
            cells = _cells(header, row, spread_short=True)
            rows += 1
            if cells is None:
                parsed.counts["spread_rows"] += 1
                continue
            day = _day(cells["交易日期"], unit)
            contract = cells["契約"].strip()
            kind = _month_kind(cells["到期月份(週別)"])
            if _session(cells) == AFTER_HOURS:
                parsed.counts["after_hours_rows"] += 1
                continue
            if kind == "spread":
                parsed.counts["spread_rows"] += 1
                continue
            if not is_stock_futures(contract):
                parsed.other_codes[contract] += 1
                continue
            groups[(day, contract)].append(
                (kind, cells["到期月份(週別)"].strip(), cells)
            )
        parsed.members.append({"name": name, "columns": len(header), "rows": rows})
    for (day, contract), items in sorted(groups.items()):
        volume = open_interest = None
        for _kind, _month, cells in items:
            volume = _add(volume, _count(cells["成交量"]))
            open_interest = _add(open_interest, _count(cells["未沖銷契約數"]))
        months = sorted(month for kind, month, _cells_ in items if kind == "month")
        if not months:
            parsed.no_near_month.append(f"{day.isoformat()} {contract}")
            continue
        near = next(c for kind, month, c in items if month == months[0])
        if sum(1 for _kind, month, _c in items if month == months[0]) != 1:
            raise LayoutError(f"{day} {contract} lists {months[0]} twice")
        parsed.rows[(day, contract)] = {
            "near_month": months[0],
            "open": _price(near["開盤價"]),
            "high": _price(near["最高價"]),
            "low": _price(near["最低價"]),
            "close": _price(near["收盤價"]),
            "settlement_price": _price(near["結算價"]),
            "volume": volume,
            "open_interest": open_interest,
        }
    return parsed


def parse_options(data: bytes, unit: Unit) -> Parsed:
    """Every product's call and put sums of an ``optDataDown`` answer."""

    parsed = Parsed()
    sums: dict[tuple[date, str], dict[str, int | None]] = {}
    for name, text in _texts(data, unit):
        rows = 0
        header: tuple[str, ...] = ()
        for header, row in _rows(
            text, OPTIONS_COLUMNS, OPTIONS_REQUIRED, trailing_empty=True
        ):
            cells = _cells(header, row, spread_short=False)
            rows += 1
            day = _day(cells["交易日期"], unit)
            product = cells["契約"].strip()
            if not product:
                raise LayoutError(f"a row without its product: {row[:4]}")
            kind = _month_kind(cells["到期月份(週別)"])
            side = cells["買賣權"].strip()
            if side not in {CALL, PUT}:
                raise LayoutError(f"unknown 買賣權 {side!r}")
            if _session(cells) == AFTER_HOURS:
                parsed.counts["after_hours_rows"] += 1
                continue
            if kind == "spread":
                raise LayoutError(f"an option spread row: {row[:4]}")
            prefix = "call" if side == CALL else "put"
            values = sums.setdefault(
                (day, product),
                {
                    "call_volume": None,
                    "put_volume": None,
                    "call_open_interest": None,
                    "put_open_interest": None,
                },
            )
            values[f"{prefix}_volume"] = _add(
                values[f"{prefix}_volume"], _count(cells["成交量"])
            )
            values[f"{prefix}_open_interest"] = _add(
                values[f"{prefix}_open_interest"], _count(cells["未沖銷契約數"])
            )
        parsed.members.append({"name": name, "columns": len(header), "rows": rows})
    parsed.rows = dict(sorted(sums.items()))
    return parsed


def parse_large_trader(data: bytes, unit: Unit) -> Parsed:
    """The product names of a 大額交易人 answer: code -> {name: [first, last]}."""

    fields = (
        LARGE_TRADER_FUTURES_FIELDS
        if unit.feed == "large-trader-futures"
        else LARGE_TRADER_OPTIONS_FIELDS
    )
    parsed = Parsed()
    for name, text in _texts(data, unit):
        rows = 0
        notes: list[str] = []
        for header, row in _rows(text, frozenset(), (), exact=fields, notes=notes):
            cells = _cells(header, row, spread_short=False)
            rows += 1
            day = _day(cells["日期"], unit).isoformat()
            code = cells["商品(契約)"].strip()
            title = re.sub(r"\s+", " ", cells["商品名稱(契約名稱)"]).strip()
            if not code or not title:
                raise LayoutError(f"a row without its product: {row[:4]}")
            span = parsed.names.setdefault(code, {}).setdefault(title, [day, day])
            span[0], span[1] = min(span[0], day), max(span[1], day)
        parsed.members.append(
            {"name": name, "columns": len(fields), "rows": rows, "notes": len(notes)}
        )
        parsed.counts["rows"] += rows
    if not parsed.counts["rows"]:
        raise LayoutError("no rows")
    return parsed


def parse_list(payload: Any, kind: str) -> dict[str, list[str]]:
    """An OpenAPI ``SSFLists``/``SSOLists`` answer: contract -> [StockCode, StockName]."""

    suffix = "F" if kind == "futures" else "O"
    if not isinstance(payload, list) or not payload:
        raise LayoutError(f"the {kind} list is not a list of rows")
    out = {}
    for item in payload:
        if not isinstance(item, dict):
            raise LayoutError(f"a {kind} list row is not an object: {item!r}")
        contract = str(item.get("Contract") or "").strip()
        code = str(item.get("StockCode") or "").strip()
        if not re.fullmatch(rf"[A-Z]{{2}}{suffix}", contract) or not code:
            raise LayoutError(f"unreadable {kind} list row {item!r}")
        out[contract] = [code, str(item.get("StockName") or "").strip()]
    return out


# --- fetching and the raw ---------------------------------------------------------


def post_form(url: str, form: dict[str, str]) -> bytes:
    """POST one form; one retry after 5 seconds on a transport error, 429 or 5xx."""

    import httpx

    headers = {"User-Agent": "taiwan-stock-research/0.1"}
    for attempt in range(2):
        sources._throttle_official_host(url)
        try:
            response = httpx.post(
                url, data=form, timeout=TIMEOUT_SECONDS, headers=headers
            )
        except httpx.TransportError as exc:
            if attempt:
                raise OfficialDataError(f"transport failed: {exc}") from exc
            time.sleep(5.0)
            continue
        if response.status_code == 429 or response.status_code >= 500:
            if attempt:
                raise OfficialDataError(f"answered {response.status_code}")
            time.sleep(5.0)
            continue
        if response.status_code != 200:
            raise OfficialDataError(f"answered {response.status_code}")
        return response.content
    raise OfficialDataError("request failed")  # pragma: no cover


def get_json(url: str) -> Any:
    return sources.fetch_json(url)


def store_answer(db: Session, run: IngestionRun, unit: Unit, data: bytes) -> RawPayload:
    """The answer kept as it came, and its raw_payloads row.

    A zip (a year file) is the file itself (``<sha256>.zip``, as
    ``worker.quarterly_xbrl`` keeps its archives); anything else (a CSV, an HTML
    page) is a JSON capture with the form and the bytes in base64, so an answer
    that is not cp950 is kept too.
    """

    if data.startswith(b"PK"):
        return store_zip(db, run, unit.endpoint, data, unit.end.isoformat())
    captured = sources.capture_payload(
        RAW_SOURCE,
        unit.endpoint,
        {
            "form": unit.form,
            "encoding": ENCODING,
            "content_base64": base64.b64encode(data).decode("ascii"),
        },
        unit.end.isoformat(),
    )
    return pipeline._upsert_raw_payload(db, run, captured)


def store_zip(
    db: Session, run: IngestionRun, endpoint: str, data: bytes, data_as_of: str
) -> RawPayload:
    """A zip kept as ``<sha256>.zip`` and its raw_payloads row."""

    digest = hashlib.sha256(data).hexdigest()
    row = db.scalar(
        select(RawPayload)
        .where(
            RawPayload.source == RAW_SOURCE,
            RawPayload.endpoint == endpoint,
            RawPayload.sha256 == digest,
        )
        .order_by(RawPayload.id)
        .limit(1)
    )
    collected = utcnow()
    if row is not None and row.payload_path:
        target = payload_file(row.payload_path)
    else:
        target = (
            sources.RAW_DIR
            / RAW_SOURCE
            / collected.strftime("%Y/%m/%d")
            / f"{digest}.zip"
        )
    state = sources.ensure_raw_file(
        target,
        data,
        {
            "source": RAW_SOURCE,
            "endpoint": endpoint,
            "sha256": digest,
            "data_as_of": data_as_of,
            "collected_at": collected.isoformat(),
        },
    )
    if state not in (None, sources.RAW_MISSING):
        sources.warn_raw(f"raw answer {target} was {state}; rewrote it")
    if row is not None:
        return row
    row = RawPayload(
        ingestion_run_id=run.id,
        source=RAW_SOURCE,
        endpoint=endpoint,
        payload_path=str(target),
        sha256=digest,
        data_as_of=data_as_of,
        collected_at=collected.astimezone(timezone.utc).replace(tzinfo=None)
        if collected.tzinfo
        else collected,
    )
    db.add(row)
    db.flush()
    return row


def _file(raw: RawPayload) -> bytes:
    path = payload_file(raw.payload_path)
    try:
        data = read_raw_file(path)
    except OSError as exc:
        raise OfficialDataError(f"raw payload {raw.id} does not read: {exc}") from exc
    if hashlib.sha256(data).hexdigest() != raw.sha256:
        raise OfficialDataError(f"raw payload {raw.id} is not the stored answer")
    return data


def read_json(raw: RawPayload) -> Any:
    try:
        return json.loads(_file(raw).decode("utf-8"))
    except ValueError as exc:
        raise OfficialDataError(f"raw payload {raw.id} is not JSON") from exc


def read_answer(raw: RawPayload) -> bytes:
    """The answer ``store_answer`` kept."""

    if str(raw.payload_path or "").endswith(".zip"):
        return _file(raw)
    payload = read_json(raw)
    try:
        return base64.b64decode(payload["content_base64"], validate=True)
    except (KeyError, TypeError, ValueError) as exc:
        raise OfficialDataError(f"raw payload {raw.id} has no answer") from exc


# --- the database -----------------------------------------------------------------


TABLES = {"futures": StockFuturesDaily, "options": OptionDailySummary}
CODE_FIELD = {"futures": "contract", "options": "product"}


def _unit_run(db: Session, unit: Unit) -> IngestionRun:
    run = db.scalar(select(IngestionRun).where(IngestionRun.request_key == unit.key))
    if run is None:
        run = IngestionRun(
            run_type=RUN_TYPE,
            source=unit.feed,
            run_date=unit.start,
            status="running",
            request_key=unit.key,
            data_as_of=unit.label,
            metadata_json={},
        )
        db.add(run)
        db.flush()
    return run


def write_unit(
    db: Session, feed: str, unit: Unit, raw: RawPayload, parsed: Parsed
) -> dict[str, int]:
    """Make the feed's rows of the unit's dates the parsed ones; the counts.

    ``instrument_id`` is left to ``resolve`` (a new row starts NULL), so a
    reread that finds the same values changes nothing.
    """

    model = TABLES[feed]
    code_field = CODE_FIELD[feed]
    kept = {
        (row.trade_date, getattr(row, code_field)): row
        for row in db.scalars(
            select(model).where(
                model.source == ROW_SOURCE,
                model.trade_date >= unit.start,
                model.trade_date <= unit.natural_end,
            )
        )
    }
    counts: Counter[str] = Counter()
    for (day, code), values in parsed.rows.items():
        fields = {
            **values,
            "data_as_of": day,
            "raw_payload_id": raw.id,
            "collected_at": raw.collected_at,
        }
        row = kept.pop((day, code), None)
        if row is None:
            db.add(
                model(
                    trade_date=day,
                    source=ROW_SOURCE,
                    instrument_id=None,
                    **{code_field: code},
                    **fields,
                )
            )
            counts["inserted"] += 1
        elif any(getattr(row, name) != value for name, value in fields.items()):
            for name, value in fields.items():
                setattr(row, name, value)
            counts["updated"] += 1
        else:
            counts["unchanged"] += 1
    for row in kept.values():
        db.delete(row)
        counts["removed"] += 1
    db.flush()
    return {
        "rows": len(parsed.rows),
        "inserted": counts["inserted"],
        "updated": counts["updated"],
        "removed": counts["removed"],
        "unchanged": counts["unchanged"],
    }


def _last_bar(db: Session) -> date | None:
    value = db.scalar(select(func.max(MarketBar.trading_date)))
    return t05st02_raw.as_day(value) if value is not None else None


def normalized_name(name: str) -> str:
    """A product or instrument name to compare: ``小型國巨期貨 -已下市`` -> ``國巨``.

    臺 is written 台 (the 2004 file's ``臺積電`` is the instrument ``台積電``).
    """

    text = re.sub(r"[\s　]+", "", name or "").replace("臺", "台")
    text = text.replace("-已下市", "")
    text = re.sub(r"期貨$", "", text)
    text = re.sub(r"^小型", "", text)
    return text.rstrip("*")


def _success_runs(db: Session, feed: str) -> list[IngestionRun]:
    return list(
        db.scalars(
            select(IngestionRun)
            .where(
                IngestionRun.run_type == RUN_TYPE,
                IngestionRun.source == feed,
                IngestionRun.status == "success",
            )
            .order_by(IngestionRun.id)
        )
    )


@dataclass
class Underlying:
    symbol: str | None
    name: str | None
    basis: str
    raw_payload_id: int | None


class Resolver:
    """Contract codes to underlyings (``taifex_contracts``' rules)."""

    def __init__(self, db: Session, matcher: Matcher) -> None:
        self.matcher = matcher
        # The lists of the last success: prefix -> (code, name, basis, raw id).
        self.listed: dict[str, tuple[str, str, str, int | None]] = {}
        lists = _success_runs(db, "lists")
        if lists:
            meta = lists[-1].metadata_json or {}
            raw_ids = meta.get("raw_payload_ids") or {}
            for kind, basis in (("options", "sso_list"), ("futures", "ssf_list")):
                for contract, (code, name) in (meta.get(kind) or {}).items():
                    # Futures first: a prefix in both lists names one stock (#1315).
                    self.listed[contract[:2]] = (code, name, basis, raw_ids.get(kind))
        # 大額交易人 names: prefix -> [(name, first, last, raw id)]; index codes.
        self.names: dict[str, list[tuple[str, date, date, int | None]]] = defaultdict(
            list
        )
        self.index_codes: set[str] = set(INDEX_LARGE_TRADER_CODES)
        for feed in ("large-trader-futures", "large-trader-options"):
            for run in _success_runs(db, feed):
                meta = run.metadata_json or {}
                raw_ids = meta.get("raw_payload_ids") or [None]
                for code, titles in (meta.get("names") or {}).items():
                    if len(code) != 2 or code in INDEX_LARGE_TRADER_CODES:
                        self.index_codes.add(code)
                        continue
                    for title, (first, last) in titles.items():
                        self.names[code].append(
                            (
                                title,
                                date.fromisoformat(first),
                                date.fromisoformat(last),
                                raw_ids[0],
                            )
                        )
        # Normalized instrument names: name -> [(symbol, first bar, last bar)].
        self.by_name: dict[str, list[tuple[str, date, date]]] = defaultdict(list)
        spans = {
            span.instrument_id: (symbol, span)
            for symbol, items in matcher.spans.items()
            for span in items
        }
        for instrument_id, name in db.execute(
            select(Instrument.id, Instrument.name).where(
                Instrument.instrument_type.in_(INSTRUMENT_TYPES)
            )
        ):
            if instrument_id in spans:
                symbol, span = spans[instrument_id]
                self.by_name[normalized_name(name)].append(
                    (symbol, span.first, span.last)
                )

    def category(self, kind: str, code: str) -> str:
        stock = is_stock_futures(code) if kind == "futures" else is_stock_option(code)
        return "stock" if stock and code not in self.index_codes else "index"

    def underlying(self, code: str, first: date, last: date) -> Underlying:
        prefix = code[:2]
        if prefix in self.listed:
            symbol, name, basis, raw_id = self.listed[prefix]
            return Underlying(symbol, name, basis, raw_id)
        slack = timedelta(days=SLACK_DAYS)
        titles = [
            item
            for item in self.names.get(prefix, [])
            if item[1] <= last + slack and first - slack <= item[2]
        ]
        if not titles:
            return Underlying(None, None, "unmatched", None)
        symbols = {
            symbol
            for title, *_rest in titles
            for symbol, bar_first, bar_last in self.by_name.get(
                normalized_name(title), []
            )
            if bar_first <= last + slack and first - slack <= bar_last
        }
        title, _first, _last, raw_id = titles[0]
        if len(symbols) == 1:
            return Underlying(symbols.pop(), title, "large_trader_name", raw_id)
        return Underlying(None, title, "ambiguous" if symbols else "unmatched", raw_id)


def resolve(
    db: Session,
    last_bar: date | None,
    reuse: Iterable[t05st02_raw.Reuse] | None = None,
) -> dict[str, Any]:
    """Rebuild ``taifex_contracts`` and the rows' ``instrument_id``; 0 requests."""

    matcher = Matcher(db, t05st02_raw.load_reuse() if reuse is None else reuse)
    resolver = Resolver(db, matcher)
    now = utcnow()
    counts: Counter[str] = Counter()
    rows_how: Counter[str] = Counter()
    unmatched: list[dict[str, Any]] = []
    index_in_stock_table: list[str] = []
    stored = {
        (row.kind, row.contract): row for row in db.scalars(select(TaifexContract))
    }
    seen = set()
    spans: dict[str, list[tuple[str, date, date, int, str]]] = {}
    # A stock underlying's two letters are resolved once, over the sessions of
    # every futures and option code that starts with them (an adjusted
    # contract like CD1 trades for weeks only; the names cover the code's span).
    prefix_span: dict[str, tuple[date, date]] = {}
    for kind, model in TABLES.items():
        code_column = getattr(model, CODE_FIELD[kind])
        spans[kind] = []
        for code, first, last, rows in db.execute(
            select(
                code_column,
                func.min(model.trade_date),
                func.max(model.trade_date),
                func.count(),
            )
            .where(model.source == ROW_SOURCE)
            .group_by(code_column)
            .order_by(code_column)
        ):
            first, last = t05st02_raw.as_day(first), t05st02_raw.as_day(last)
            category = resolver.category(kind, code)
            spans[kind].append((code, first, last, rows, category))
            if category == "stock":
                low, high = prefix_span.get(code[:2], (first, last))
                prefix_span[code[:2]] = (min(low, first), max(high, last))
    found_by_prefix = {
        prefix: resolver.underlying(prefix, low, high)
        for prefix, (low, high) in sorted(prefix_span.items())
    }
    for kind, model in TABLES.items():
        code_column = getattr(model, CODE_FIELD[kind])
        for code, first, last, rows, category in spans[kind]:
            if category == "stock":
                found = found_by_prefix[code[:2]]
            else:
                found = Underlying(None, None, "index", None)
                if kind == "futures":
                    index_in_stock_table.append(code)
            instrument_id = None
            if found.symbol and last_bar is not None:
                instrument_id, _how = matcher.match(found.symbol, min(last, last_bar))
            values = {
                "category": category,
                "underlying_code": code[:2] if category == "stock" else None,
                "symbol": found.symbol,
                "name": found.name,
                "instrument_id": instrument_id,
                "basis": found.basis,
                "first_date": first,
                "last_date": last,
                "source": ROW_SOURCE,
                "data_as_of": last,
                "raw_payload_id": found.raw_payload_id,
            }
            seen.add((kind, code))
            row = stored.get((kind, code))
            if row is None:
                db.add(
                    TaifexContract(kind=kind, contract=code, collected_at=now, **values)
                )
                counts["contracts_inserted"] += 1
            elif any(getattr(row, name) != value for name, value in values.items()):
                for name, value in values.items():
                    setattr(row, name, value)
                row.collected_at = now
                counts["contracts_updated"] += 1
            else:
                counts["contracts_unchanged"] += 1
            counts[f"{kind}_{found.basis}"] += 1
            if category == "stock" and found.symbol is None:
                if len(unmatched) < MAX_LISTED:
                    unmatched.append(
                        {
                            "kind": kind,
                            "contract": code,
                            "first": first.isoformat(),
                            "last": last.isoformat(),
                            "rows": rows,
                            "basis": found.basis,
                            "name": found.name,
                        }
                    )
            changes = []
            for row_id, day, current in db.execute(
                select(model.id, model.trade_date, model.instrument_id).where(
                    code_column == code, model.source == ROW_SOURCE
                )
            ):
                day = t05st02_raw.as_day(day)
                if found.symbol is None:
                    target, how = None, found.basis
                elif last_bar is None or day > last_bar + timedelta(days=SLACK_DAYS):
                    target, how = None, "after_last_bar"
                else:
                    target, how = matcher.match(found.symbol, day)
                rows_how[f"{kind}:{how}"] += 1
                if target != current:
                    changes.append({"id": row_id, "instrument_id": target})
            if changes:
                db.execute(update(model), changes)
                counts[f"{kind}_instrument_updates"] += len(changes)
    for key, row in stored.items():
        if key not in seen:
            db.delete(row)
            counts["contracts_removed"] += 1
    db.commit()
    return {
        **dict(sorted(counts.items())),
        "rows": dict(sorted(rows_how.items())),
        "unmatched_contracts": unmatched,
        "index_in_stock_table": index_in_stock_table,
    }


# --- the run ----------------------------------------------------------------------


def _empty_counts() -> dict[str, Any]:
    return {
        "units": 0,
        "done_before": 0,
        "requested": 0,
        "reapplied": 0,
        "not_reapplied": 0,
        "success": 0,
        "failed": 0,
        "failed_units": [],
        "stopped": None,
        "not_asked_after_stop": 0,
        "rows": 0,
        "inserted": 0,
        "updated": 0,
        "removed": 0,
        "unchanged": 0,
        "after_hours_rows": 0,
        "spread_rows": 0,
        "no_near_month": [],
        "columns": Counter(),
    }


def _progress(done: int, total: int, requests: int, started: float) -> None:
    print(
        f'{{"done": {done}, "of": {total}, "requests": {requests}, '
        f'"seconds": {round(time.monotonic() - started, 1)}}}',
        file=sys.stderr,
        flush=True,
    )


PARSERS: dict[str, Callable[[bytes, Unit], Parsed]] = {
    "futures": parse_futures,
    "options": parse_options,
    "large-trader-futures": parse_large_trader,
    "large-trader-options": parse_large_trader,
}


def backfill(
    db: Session,
    first_month: date | None = None,
    last_month: date | None = None,
    *,
    feeds: list[str] | None = None,
    reapply: bool = False,
    max_requests: int | None = None,
    reuse: Iterable[t05st02_raw.Reuse] | None = None,
    post: Callable[[str, dict[str, str]], bytes] = post_form,
    fetch_json: Callable[[str], Any] = get_json,
    now: Callable[[], datetime] = utcnow,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    if max_requests is not None and max_requests < 1:
        raise Refused("--max-requests must be 1 or more")
    names = list(dict.fromkeys(feeds or FEEDS))
    unknown = [name for name in names if name not in FEEDS]
    if unknown:
        raise Refused(f"unknown feeds {unknown}; known: {list(FEEDS)}")
    for model in (StockFuturesDaily, OptionDailySummary, TaifexContract):
        if not inspect(db.get_bind()).has_table(model.__tablename__):
            raise Refused(f"{model.__tablename__} is missing: run init-db first")
    yesterday = _taipei(now()).date() - timedelta(days=1)
    first = first_month or date(FUTURES_FIRST_YEAR, 1, 1)
    last = last_month or yesterday.replace(day=1)
    if last < first:
        raise Refused("--to is before --from")
    started = time.monotonic()
    result = {name: _empty_counts() for name in names}
    plan = [
        unit
        for name in FEEDS
        if name in names
        for unit in plan_units(db, name, first, last, yesterday)
    ]
    db.commit()
    requests = 0
    failures_in_a_row = 0
    aborted = None
    layout_streak: dict[str, list[Any]] = {}  # feed -> [count, first unit, error]
    for done, unit in enumerate(plan, start=1):
        if done % PROGRESS_EVERY == 0:
            _progress(done, len(plan), requests, started)
        counts = result[unit.feed]
        counts["units"] += 1
        if counts["stopped"]:
            counts["not_asked_after_stop"] += 1
            continue
        run = _unit_run(db, unit)
        meta = run.metadata_json or {}
        success = run.status == "success"
        whole = success and meta.get("end") == unit.natural_end.isoformat()
        if unit.feed == "lists":
            whole = success
        if reapply:
            if not success:
                counts["not_reapplied"] += 1
                continue
        elif whole:
            counts["done_before"] += 1
            continue
        if max_requests is not None and requests >= max_requests and not reapply:
            aborted = f"--max-requests {max_requests} reached"
            break
        kept_raw_ids: list[int] = []

        def ask(call: Callable[[], Any]) -> Any:
            nonlocal requests, failures_in_a_row
            wait = quiet_wait_seconds(now())
            if wait > 0:
                sleep(wait)
            requests += 1
            counts["requested"] += 1
            try:
                answer = call()
            except Exception as exc:  # the source's failure, never a crash
                failures_in_a_row += 1
                raise OfficialDataError(f"request failed: {exc}") from exc
            failures_in_a_row = 0
            return answer

        try:
            if unit.feed == "lists":
                metadata = _do_lists(
                    db,
                    run,
                    unit,
                    meta,
                    reapply,
                    lambda url: ask(lambda: fetch_json(url)),
                )
                kept_raw_ids.extend(metadata["raw_payload_ids"].values())
            else:
                if reapply:
                    raw = db.get(RawPayload, (meta.get("raw_payload_ids") or [0])[0])
                    if raw is None:
                        raise OfficialDataError("the stored unit has no raw payload")
                    data = read_answer(raw)
                    counts["reapplied"] += 1
                else:
                    data = ask(lambda: post(unit.url, unit.form))
                    if not isinstance(data, (bytes, bytearray)):
                        raise LayoutError("the answer is not bytes")
                    raw = store_answer(db, run, unit, bytes(data))
                    kept_raw_ids.append(raw.id)
                parsed = PARSERS[unit.feed](bytes(data), unit)
                metadata = {
                    "start": unit.start.isoformat(),
                    "end": unit.end.isoformat(),
                    "raw_payload_ids": [raw.id],
                    "members": parsed.members,
                    **{k: v for k, v in sorted(parsed.counts.items())},
                }
                if unit.feed in TABLES:
                    written = write_unit(db, unit.feed, unit, raw, parsed)
                    days = sorted({day for day, _code in parsed.rows})
                    metadata.update(
                        written,
                        trade_days=len(days),
                        first_day=days[0].isoformat() if days else None,
                        last_day=days[-1].isoformat() if days else None,
                        codes=len({code for _day, code in parsed.rows}),
                        no_near_month=parsed.no_near_month[:MAX_LISTED],
                        other_codes=dict(sorted(parsed.other_codes.items())),
                    )
                    for key in ("rows", "inserted", "updated", "removed", "unchanged"):
                        counts[key] += written[key]
                    counts["no_near_month"].extend(parsed.no_near_month)
                else:
                    metadata["names"] = parsed.names
                    counts["rows"] += parsed.counts["rows"]
                for key in ("after_hours_rows", "spread_rows"):
                    counts[key] += parsed.counts[key]
                for member in parsed.members:
                    counts["columns"][str(member["columns"])] += 1
        except OfficialDataError as exc:
            # Nothing of the unit was written (it fails before write_unit); the
            # answers that came stay, to read what came.
            run.status = "failed"
            run.error = str(exc)
            run.finished_at = utcnow()
            failed_meta = {**(run.metadata_json or {}), "error": str(exc)}
            if kept_raw_ids:
                failed_meta["failed_raw_payload_ids"] = kept_raw_ids
            run.metadata_json = failed_meta
            db.commit()
            counts["failed"] += 1
            if len(counts["failed_units"]) < MAX_LISTED:
                counts["failed_units"].append({"unit": unit.label, "error": str(exc)})
            if isinstance(exc, LayoutError):
                streak = layout_streak.setdefault(unit.feed, [0, unit.label, str(exc)])
                streak[0] += 1
                if streak[0] >= LAYOUT_STOP_AFTER:
                    counts["stopped"] = {
                        "reason": f"{streak[0]} units in a row did not read",
                        "first_unit": streak[1],
                        "error": streak[2],
                    }
            else:
                layout_streak.pop(unit.feed, None)
            if failures_in_a_row >= ABORT_AFTER_FAILURES:
                aborted = f"{failures_in_a_row} failed requests in a row"
                break
            continue
        layout_streak.pop(unit.feed, None)
        run.status = "success"
        run.error = None
        run.records = metadata.get("rows")
        run.finished_at = utcnow()
        run.metadata_json = metadata
        db.commit()
        counts["success"] += 1
    contracts = resolve(db, _last_bar(db), reuse)
    for counts in result.values():
        counts["changed"] = counts["inserted"] + counts["updated"] + counts["removed"]
        counts["columns"] = dict(sorted(counts["columns"].items()))
        counts["no_near_month"] = counts["no_near_month"][:MAX_LISTED]
    failed = sum(counts["failed"] for counts in result.values())
    stopped = any(counts["stopped"] for counts in result.values())
    contract_changes = sum(
        contracts.get(key, 0)
        for key in (
            "contracts_inserted",
            "contracts_updated",
            "contracts_removed",
            "futures_instrument_updates",
            "options_instrument_updates",
        )
    )
    return {
        "status": "partial" if failed or aborted or stopped else "success",
        "from": first.strftime("%Y-%m"),
        "to": last.strftime("%Y-%m"),
        "requests": requests,
        "aborted": aborted,
        "changed": sum(counts["changed"] for counts in result.values())
        + contract_changes,
        "feeds": result,
        "contracts": contracts,
        "duration_seconds": round(time.monotonic() - started, 1),
    }


def _do_lists(
    db: Session,
    run: IngestionRun,
    unit: Unit,
    meta: dict[str, Any],
    reapply: bool,
    ask: Callable[[str], Any],
) -> dict[str, Any]:
    out: dict[str, Any] = {"end": unit.end.isoformat(), "raw_payload_ids": {}}
    for kind, url in (("futures", SSF_LIST), ("options", SSO_LIST)):
        if reapply:
            raw = db.get(RawPayload, (meta.get("raw_payload_ids") or {}).get(kind))
            if raw is None:
                raise OfficialDataError(f"the stored {kind} list has no raw payload")
            payload = read_json(raw)
        else:
            payload = ask(url)
            captured = sources.capture_payload(
                LIST_RAW_SOURCE, url, payload, unit.end.isoformat()
            )
            raw = pipeline._upsert_raw_payload(db, run, captured)
        out[kind] = parse_list(payload, kind)
        out["raw_payload_ids"][kind] = raw.id
    out["rows"] = len(out["futures"]) + len(out["options"])
    return out


def run_backfill(
    first: str | None = None,
    last: str | None = None,
    *,
    feeds: list[str] | None = None,
    reapply: bool = False,
    max_requests: int | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """``worker.cli taifex-daily backfill``: refused off the research DB."""

    refused = research_refusal(db_path)
    if refused is not None:
        return {"status": "refused", "error": refused}
    try:
        first_month = parse_month(first) if first else None
        last_month = parse_month(last) if last else None
    except Refused as exc:
        return {"status": "refused", "error": str(exc)}
    from app.db import SessionLocal

    previous = sources.set_minimum_host_interval(REQUEST_INTERVAL_SECONDS)
    try:
        with SessionLocal() as db:
            try:
                return backfill(
                    db,
                    first_month,
                    last_month,
                    feeds=feeds,
                    reapply=reapply,
                    max_requests=max_requests,
                )
            except Refused as exc:
                db.rollback()
                return {"status": "refused", "error": str(exc)}
    finally:
        sources.set_minimum_host_interval(previous)


__all__: Iterable[str] = (
    "backfill",
    "parse_futures",
    "parse_options",
    "parse_large_trader",
    "resolve",
    "run_backfill",
)
