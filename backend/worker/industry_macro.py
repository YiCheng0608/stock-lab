"""Monthly industry series and country ETFs of the research database (Issue #1776).

Three official monthly sources and one daily one, never merged (#1458 回報
7591263387 第 ④ 節, 決定 7591638840; the user's conditions in #1 7941424857:
the research database only, never shown or passed on, the files never in the
repo, the production database the empty tables and no schedule):

* ``moea_export_orders``: 經濟部統計處's 外銷訂單 (total, 11 goods, areas) and
  海外生產比;
* ``moea_industrial_production``: its 工業生產指數 by industry code (``d.csv``);
* ``mof_trade``: 財政部統計處's 進出口 by goods (8380) and by HS section (8383);
* ``finmind_us_stock``: FinMind ``USStockPrice`` of the ETFs of ``ETFS``, with
  the adjusted close, into ``country_etf_daily``.  Not ``instruments`` nor
  ``market_bars``: what no page, briefing, list or job knows, none can read.

Two steps.  ``fetch`` asks each URL of ``FILES`` once and keeps the answers and
``manifest.json`` in a directory; it opens no database.  ``apply`` reads that
directory, stores each file as raw and writes the rows; it sends no request.
A file is written whole or not at all: a text that is not a number, a month
twice or a table that is not the expected one fails it.  A cell with no number
is NULL with ``value_status`` ``blank``, never 0; so is a 0 of 礦產品 before
2014-04 (``MINERALS_FROM``), months the source did not give it apart.

Versions (``vintage``): the Taipei date the file was fetched.  A value that has
not changed adds no row, a changed one adds a row of the new day.  The files
carry only the latest, revised values, so everything before the first vintage
is **not point-in-time**.

Dates (``available_date``, the first TWSE session on which a study may use the
value; ``available_rule`` names the rule).  The rule's own day never counts:

* ``moea_after_next_month_end``: the first session after the last day of M + 1,
  for M February to November.  經濟部 says the 20th to the 23rd, later over a
  weekend, and after the Lunar New Year holiday for the two months it can meet:
* ``moea_january_after_10_march`` (2026-01 came on 4 and 5 March) and
  ``moea_december_after_10_february`` (2022-12 on 31 January and 1 February);
* ``mof_after_15th_next_month``: the first session after the 15th of M + 1,
  but for January ``mof_january_after_february_end``;
* ``session_after_us_close``: an ETF's day D, the first session after D;
* ``first_research_session``: the rule's day is before the database's first
  session, so the value was public on every day a study can stand on; dated
  that first session, so ``available_date <= T`` alone is the right filter;
* ``after_revision``: a changed value, or a month first seen after an earlier
  vintage: not before its rule, nor before the first session after its vintage.

NULL while the session is not known yet; a later ``apply`` fills it.  A study
reads through ``visible_macro`` and ``visible_etf``.
"""

from __future__ import annotations

import bisect
import csv
import hashlib
import io
import json
import math
import re
import time
from collections import Counter
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

from sqlalchemy import func, insert, inspect, select, update
from sqlalchemy.orm import Session

from app import config
from app.clock import utcnow
from app.models import (
    CountryEtfDaily,
    IndustryMacroMonthly,
    IngestionRun,
    Instrument,
    MarketBar,
    RawPayload,
)
from worker import pipeline, sources
from worker.governance_evaluations import Pacer
from worker.io_tables import SECTOR_MAP, load_sector_map, session_after
from worker.quarterly_xbrl import research_refusal
from worker.sbl_daytrade_backfill import BAR_TYPES
from worker.sources import OfficialDataError
from worker.tip_notices import wrap_body

TAIPEI = ZoneInfo("Asia/Taipei")

ORDERS = "moea_export_orders"
PRODUCTION = "moea_industrial_production"
TRADE = "mof_trade"
ETF_SOURCE = "finmind_us_stock"
RUN_TYPE = "industry_macro"
REQUEST_KEY = "industry_macro:{key}:{day}"

REQUEST_INTERVAL_SECONDS = 3.6
REQUEST_TIMEOUT_SECONDS = 120.0
ABORT_AFTER_FAILURES = 3
MAX_FILE_BYTES = 64 * 1024 * 1024
# A generic client name: no project, person or address goes to the sources.
USER_AGENT = "python-httpx"
# Beside Pacer's own quiet times (21:15-23:30 and around the even hours).
MORNING_QUIET = (8 * 60 + 15, 8 * 60 + 50)

VALUE = "value"
BLANK = "blank"

MOEA_RULE = "moea_after_next_month_end"
MOEA_JANUARY_RULE = "moea_january_after_10_march"
MOEA_DECEMBER_RULE = "moea_december_after_10_february"
MOF_RULE = "mof_after_15th_next_month"
MOF_JANUARY_RULE = "mof_january_after_february_end"
ETF_RULE = "session_after_us_close"
FIRST_RULE = "first_research_session"
REVISION_RULE = "after_revision"


class MacroFileError(OfficialDataError):
    """A file of a source that does not read; nothing of it is written."""


class Refused(ValueError):
    """Arguments or a database the run refuses."""


# --- dates --------------------------------------------------------------------------


def rule_of(source: str, period: str) -> tuple[date, str]:
    """The day by which ``period`` is taken as published, and the rule's name
    (決定 7968711194); a study may use it from the session after that day."""

    year, month = int(period[:4]), int(period[5:7])
    following = date(year + month // 12, month % 12 + 1, 1)
    month_end = (following + timedelta(days=31)).replace(day=1) - timedelta(days=1)
    if source == TRADE:
        if month == 1:
            return month_end, MOF_JANUARY_RULE
        return following.replace(day=15), MOF_RULE
    if month == 1:
        return date(year, 3, 10), MOEA_JANUARY_RULE
    if month == 12:
        return date(year + 1, 2, 10), MOEA_DECEMBER_RULE
    return month_end, MOEA_RULE


class Sessions:
    """The first TWSE session after a day: the bars, then the stored calendar."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.days: list[date] = sorted(
            db.scalars(
                select(MarketBar.trading_date)
                .join(Instrument, Instrument.id == MarketBar.instrument_id)
                .where(
                    Instrument.exchange == "TWSE",
                    Instrument.instrument_type.in_(BAR_TYPES),
                )
                .distinct()
            )
        )
        self.cache: dict[date, date | None] = {}

    def after(self, day: date) -> date | None:
        at = bisect.bisect_right(self.days, day)
        if at < len(self.days):
            return self.days[at]
        if day not in self.cache:
            self.cache[day] = session_after(self.db, day)
        return self.cache[day]

    def dated(self, day: date, rule: str) -> tuple[date | None, str]:
        """(available_date, available_rule) of what is known from ``day``."""

        if self.days and day < self.days[0]:
            return self.days[0], FIRST_RULE
        return self.after(day), rule

    def revised(self, day: date, vintage: date) -> date | None:
        """Not before ``day``'s session, nor before the one after ``vintage``."""

        by_rule, came = self.after(day), self.after(vintage)
        return None if by_rule is None or came is None else max(by_rule, came)


def taipei(moment: datetime) -> datetime:
    """``moment`` in Taipei; a naive one is UTC (``app.clock.utcnow``)."""

    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(TAIPEI)


# --- what a study may read ----------------------------------------------------------


def visible_macro(
    db: Session,
    as_of: date,
    *,
    source: str | None = None,
    series_codes: Iterable[str] | None = None,
) -> list[IndustryMacroMonthly]:
    """The values a study standing on ``as_of`` may use: ``available_date`` on or
    before it, of each month the latest vintage among those."""

    query = select(IndustryMacroMonthly).where(
        IndustryMacroMonthly.available_date <= as_of
    )
    if source is not None:
        query = query.where(IndustryMacroMonthly.source == source)
    if series_codes is not None:
        query = query.where(IndustryMacroMonthly.series_code.in_(sorted(series_codes)))
    newest: dict[tuple[str, str, str], IndustryMacroMonthly] = {}
    for row in db.scalars(query.order_by(IndustryMacroMonthly.vintage)):
        newest[(row.source, row.series_code, row.period)] = row
    return [newest[key] for key in sorted(newest)]


def visible_etf(db: Session, as_of: date, symbol: str) -> list[CountryEtfDaily]:
    """The sessions of ``symbol`` a study standing on ``as_of`` may use."""

    return list(
        db.scalars(
            select(CountryEtfDaily)
            .where(
                CountryEtfDaily.symbol == symbol,
                CountryEtfDaily.available_date <= as_of,
            )
            .order_by(CountryEtfDaily.trading_date)
        )
    )


# --- the map of goods to industries -------------------------------------------------

# Beside io_sector_map.json, which it goes through.
GOODS_MAP = (
    Path(__file__).resolve().parents[2] / "tools/research/export_order_sector_map.json"
)
COVERAGE_TOLERANCE = 1e-5


@dataclass(frozen=True)
class MappedIndustry:
    code: str  # TWSE／TPEx industry code
    coverage: float  # the weight of its sectors that some goods reach
    full: bool
    goods: dict[str, tuple[str, ...]]  # sector -> the goods that reach it


def load_goods_map(path: Path = GOODS_MAP) -> dict[str, MappedIndustry]:
    """{industry code: MappedIndustry} of the codes some goods reach, computed
    through ``io_sector_map.json`` and checked against the lists the file states
    (``full``, ``partial``).  Raises ValueError when they do not agree."""

    data = json.loads(path.read_text(encoding="utf-8"))
    industries = load_sector_map()
    known = set(json.loads(SECTOR_MAP.read_text(encoding="utf-8"))["sectors"])
    reach: dict[str, list[str]] = {}
    for goods, entry in data["goods"].items():
        if not entry.get("reason"):
            raise ValueError(f"{goods} has no reason")
        unknown = sorted(set(entry["sectors"]) - known)
        if unknown or not entry["sectors"]:
            raise ValueError(f"{goods} names no sector or unknown ones {unknown}")
        for sector in entry["sectors"]:
            reach.setdefault(sector, []).append(goods)
    out: dict[str, MappedIndustry] = {}
    for code, weights in industries.items():
        reached = {s: tuple(reach[s]) for s in weights if s in reach}
        if not reached:
            continue
        coverage = sum(weights[s] for s in reached)
        full = set(reached) == set(weights)
        out[code] = MappedIndustry(code, coverage, full, reached)
        if full:
            continue
        stated = data["partial"].get(code)
        if stated is None or not stated.get("reason"):
            raise ValueError(f"{code} is partly reached and not stated so")
        if sorted(stated["missing"]) != sorted(set(weights) - set(reached)):
            raise ValueError(f"{code}'s missing sectors are not {stated['missing']}")
        if abs(stated["coverage"] - coverage) > COVERAGE_TOLERANCE:
            raise ValueError(f"{code}'s coverage is {coverage}")
    if sorted(c for c, m in out.items() if m.full) != sorted(data["full"]):
        raise ValueError("the fully reached codes are not the stated ones")
    if sorted(c for c, m in out.items() if not m.full) != sorted(data["partial"]):
        raise ValueError("the partly reached codes are not the stated ones")
    return out


# --- the files ----------------------------------------------------------------------


@dataclass(frozen=True)
class SourceFile:
    key: str  # the manifest's key and the file's name
    source: str
    url: str
    endpoint: str  # the row's, short; the raw payload keeps the URL
    raw_source: str  # raw_payloads.source and the raw directory
    title: str = ""  # what the file must say it is


@dataclass(frozen=True)
class Observation:
    series_code: str
    series_name: str
    unit: str
    period: str  # YYYY-MM
    value: float | None
    value_status: str


@dataclass(frozen=True)
class EtfBar:
    trading_date: date
    open: float
    high: float
    low: float
    close: float
    adj_close: float
    volume: int | None


NO_FIGURE = "－"  # 財政部's cell with no figure
_NUMBER = re.compile(r"^-?\d+(\.\d+)?$")


def number(text: str, where: str) -> tuple[float | None, str]:
    """A cell's value and status: blank, or a finite number; else the file fails."""

    text = text.strip()
    if text in ("", NO_FIGURE):
        return None, BLANK
    if not _NUMBER.match(text):
        raise MacroFileError(f"{where}: {text!r} is not a number")
    return float(text), VALUE


# EWY, FXI and EWJ by #1776; EWH and SPY for the two places with the most rows of
# ``xbrl_investees`` after them, tax havens and Taiwan left out (提問 7967024417).
ETFS = ("EWY", "FXI", "EWJ", "EWH", "SPY")
ETF_START = "1990-01-01"
ETF_END = "2026-12-22"
FINMIND = "https://api.finmindtrade.com/api/v4/data"


def etf_url(symbol: str) -> str:
    query = {
        "dataset": "USStockPrice",
        "data_id": symbol,
        "start_date": ETF_START,
        "end_date": ETF_END,
    }
    return f"{FINMIND}?{urlencode(query)}"


def parse_etf(spec: SourceFile, body: bytes) -> list[EtfBar]:
    """The sessions of a ``USStockPrice`` answer: only this symbol's, each once,
    five positive prices; a volume of 0 is no published volume (NULL)."""

    symbol = spec.title
    try:
        payload = json.loads(body)
    except ValueError as exc:
        raise MacroFileError(f"{symbol}: the answer is not JSON") from exc
    rows = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(rows, list) or payload.get("status") != 200 or not rows:
        raise MacroFileError(f"{symbol}: the answer is not a success with rows")
    out: dict[date, EtfBar] = {}
    for row in rows:
        if row.get("stock_id") != symbol:
            raise MacroFileError(f"{symbol}: a row of {row.get('stock_id')!r}")
        try:
            day = date.fromisoformat(row["date"])
            prices = [float(row[name]) for name in ("Open", "High", "Low", "Close")] + [
                float(row["Adj_Close"])
            ]
            volume = int(row["Volume"])
        except (KeyError, TypeError, ValueError) as exc:
            raise MacroFileError(f"{symbol}: a row does not read: {row}") from exc
        if day in out:
            raise MacroFileError(f"{symbol}: {day} twice")
        if not all(math.isfinite(p) and p > 0 for p in prices) or volume < 0:
            raise MacroFileError(f"{symbol} {day}: a price or volume is not one")
        out[day] = EtfBar(day, *prices, volume or None)
    return [out[day] for day in sorted(out)]


MOEA = "https://service.moea.gov.tw/EE520/opendata/"
MOF = "https://web02.mof.gov.tw/njswww/webMain.aspx"
MOF_QUERY = (
    "sys=220&ym=9000&kind=21&type=4&funid={funid}&cycle=41&outmode=12"
    "&compmode=00&outkind=1&fld0=1&{select}&utf=1"
)
# (key, the file's name as data.gov.tw registers it, the goods or table).
_ORDER_FILES = (
    ("orders_total", "b.csv", "total"),
    ("orders_ict", "經濟部統計處_外銷訂單_資訊通訊產品.csv", "資訊與通信產品"),
    ("orders_electronics", "經濟部統計處_外銷訂單_電子產品.csv", "電子產品"),
    ("orders_optical", "經濟部統計處_外銷訂單_光學器材.csv", "光學器材"),
    ("orders_metals", "經濟部統計處_外銷訂單_基本金屬.csv", "基本金屬及其製品"),
    ("orders_plastics", "經濟部統計處_外銷訂單_塑橡膠製品.csv", "塑膠、橡膠及其製品"),
    ("orders_chemicals", "經濟部統計處_外銷訂單_化學品.csv", "化學品"),
    ("orders_machinery", "經濟部統計處_外銷訂單_機械.csv", "機械"),
    ("orders_electrical", "經濟部統計處_外銷訂單_電機產品.csv", "電機產品"),
    ("orders_textiles", "經濟部統計處_外銷訂單_紡織品.csv", "紡織品"),
    ("orders_transport", "統計處外銷訂單_運輸工具.csv", "運輸工具及其設備"),
    ("orders_minerals", "經濟部統計處_外銷訂單_礦產品.csv", "礦產品"),
    ("orders_area", "經濟部統計處_外銷訂單_按地區分.csv", "area"),
    ("orders_overseas", "經濟部統計處_外銷訂單_海外生產比_按月.csv", "overseas"),
)
# (key, funid, the selection, data.gov.tw's dataset).
_MOF_FILES = (
    (
        "trade_exports",
        "i8121",
        "codlst0=1101111010100011110111100111110110100",
        "8380",
    ),
    (
        "trade_imports",
        "i8122",
        "codlst0=11100011010101000111111101001000001101",
        "8381",
    ),
    ("trade_hs", "i8141", "codlst0=11&codlst1=" + "1" * 130, "8383"),
)

FILES: tuple[SourceFile, ...] = (
    *(
        SourceFile(key, ORDERS, MOEA + quote(name), name, "moea", title)
        for key, name, title in _ORDER_FILES
    ),
    SourceFile("production", PRODUCTION, MOEA + "d.csv", "d.csv", "moea"),
    *(
        SourceFile(
            key,
            TRADE,
            f"{MOF}?{MOF_QUERY.format(funid=funid, select=select_)}",
            f"njswww {funid} ({dataset})",
            "mof",
            funid,
        )
        for key, funid, select_, dataset in _MOF_FILES
    ),
    *(
        SourceFile(
            f"etf_{symbol.lower()}",
            ETF_SOURCE,
            etf_url(symbol),
            "USStockPrice",
            "finmind",
            symbol,
        )
        for symbol in ETFS
    ),
)
FILE_KEYS = tuple(spec.key for spec in FILES)
_BY_URL = {spec.url: spec for spec in FILES}


def _table(spec: SourceFile, body: bytes) -> tuple[list[str], list[list[str]]]:
    """The head and the rows of a CSV, each as wide as the head."""

    try:
        text = body.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise MacroFileError(f"{spec.key}: not UTF-8") from exc
    rows = [row for row in csv.reader(io.StringIO(text)) if row]
    if len(rows) < 2:
        raise MacroFileError(f"{spec.key}: no rows")
    if any(len(row) != len(rows[0]) for row in rows):
        raise MacroFileError(f"{spec.key}: a row is not as wide as the head")
    return rows[0], rows[1:]


def roc_month(text: str, where: str) -> str:
    """YYYY-MM of 民國 ``07301`` or ``90年 1月``."""

    found = re.fullmatch(r"(\d{3})(\d{2})|(\d{2,3})年\s*(\d{1,2})月", text.strip())
    if found is None:
        raise MacroFileError(f"{where}: {text!r} is not a month")
    year, month = (int(part) for part in found.groups() if part is not None)
    if not 1 <= month <= 12:
        raise MacroFileError(f"{where}: {text!r} is not a month")
    return f"{year + 1911}-{month:02d}"


def _checked(spec: SourceFile, found: list[Observation]) -> list[Observation]:
    seen: set[tuple[str, str]] = set()
    for obs in found:
        if (obs.series_code, obs.period) in seen:
            raise MacroFileError(f"{spec.key}: {obs.series_code} {obs.period} twice")
        seen.add((obs.series_code, obs.period))
    if not found:
        raise MacroFileError(f"{spec.key}: no month")
    return found


# The heads of 經濟部's files; what the file of each kind says in 統計項目.
_MONTH, _UNIT = "資料期(民國年)", "計量單位"
_MOEA_HEADS = {
    "total": [
        "統計項目",
        _MONTH,
        "統計值(美元)",
        "計量單位(美元)",
        "統計值(新台幣)",
        "計量單位(新台幣)",
    ],
    "goods": ["統計項目", "貨品別", _MONTH, "統計值(金額)", _UNIT],
    "area": ["統計項目", "地區代碼", "地區別", _MONTH, "統計值(金額)", _UNIT],
    "overseas": ["統計項目", "貨品代碼", "貨品別", _MONTH, "統計值(比率)", _UNIT],
    "production": ["統計項目", "行業代碼", "行業別", _MONTH, "統計值(指數)", _UNIT],
}
_MOEA_ITEMS = {
    "total": "外銷訂單金額",
    "goods": "外銷訂單金額_美元",
    "area": "外銷訂單金額_美元",
    "overseas": "海外生產比",
    "production": "生產指數",
}


# 礦產品 is a 0 in every month before this one, in the orders (from 1984-01) and
# in 海外生產比 (from 1999-01), and 1,378 and 1.78 in it: not given apart, not none.
MINERALS = ("goods:礦產品", "overseas:礦產品")
MINERALS_FROM = "2014-04"


def _not_given(obs: Observation) -> bool:
    return obs.series_code in MINERALS and obs.period < MINERALS_FROM and obs.value == 0


def parse_moea(spec: SourceFile, body: bytes) -> list[Observation]:
    """A 經濟部 file.  Codes: ``total:USD``, ``total:TWD``, ``goods:<貨品>``,
    ``area:<地區>``, ``overseas:<貨品>`` and ``ip:<行業代碼>``."""

    if spec.source == PRODUCTION:
        kind = "production"
    else:
        kind = spec.title if spec.title in _MOEA_HEADS else "goods"
    head, rows = _table(spec, body)
    if head != _MOEA_HEADS[kind]:
        raise MacroFileError(f"{spec.key}: the head is {head}")
    out: list[Observation] = []
    for row in rows:
        if row[0].strip() != _MOEA_ITEMS[kind]:
            raise MacroFileError(f"{spec.key}: a row of {row[0]!r}")
        at = head.index(_MONTH)
        period = roc_month(row[at], spec.key)
        where = f"{spec.key} {period}"
        if kind == "total":
            for code, name, cell, unit in (
                ("total:USD", "外銷訂單總額（美元）", row[2], row[3]),
                ("total:TWD", "外銷訂單總額（新臺幣）", row[4], row[5]),
            ):
                out.append(
                    Observation(code, name, unit.strip(), period, *number(cell, where))
                )
            continue
        name = row[at - 1].strip()
        if kind == "goods" and name != spec.title:
            raise MacroFileError(f"{spec.key}: a row of {name!r}, not {spec.title}")
        code, label = {
            "goods": (f"goods:{name}", f"外銷訂單 {name}"),
            "area": (f"area:{name}", f"外銷訂單 {name}"),
            "overseas": (f"overseas:{name}", f"海外生產比 {name}"),
            "production": (f"ip:{row[1].strip()}", f"工業生產指數 {name}"),
        }[kind]
        out.append(
            Observation(
                code, label, row[at + 2].strip(), period, *number(row[at + 1], where)
            )
        )
    out = [
        replace(o, value=None, value_status=BLANK) if _not_given(o) else o for o in out
    ]
    return _checked(spec, out)


_TRADE_FLOWS = {"i8121": "exports", "i8122": "imports"}
_FLOW_NAMES = {"exports": "出口", "imports": "進口"}
_MEASURE = re.compile(r"按美元計算\((百萬美元|千美元)\)")
# A year's own row, the running one with its months: 「90年」, 「115年 (1~11月)」.
_YEAR_ROW = re.compile(r"\d{2,3}年(\s*\(1~\d{1,2}月\))?")
_SECTION = re.compile(r"第([一二三四五六七八九十]+)類\s+(.+)")
_DIGITS = "一二三四五六七八九"
SECTIONS = tuple(
    (tens + ones) or "" for tens in ("", "十", "二十") for ones in ("", *_DIGITS)
)[1:22]
# Columns kept of each table: the goods, or both flows' total and 21 sections.
_TRADE_COLUMNS = {"i8121": 24, "i8122": 20, "i8141": 2 * (len(SECTIONS) + 1)}
HS_TOTAL, HS_REST = "總計", "其他"


def _trade_column(spec: SourceFile, title: str) -> tuple[str, str, str] | None:
    """(code, name, unit) of a column; None for an HS chapter or the rest outside
    the 21 sections (only the raw has those)."""

    parts = [part.strip() for part in title.split("/ ")]
    unit = _MEASURE.fullmatch(parts[0])
    if unit is None:
        raise MacroFileError(f"{spec.key}: a column is {title!r}")
    if spec.title in _TRADE_FLOWS:
        flow = _TRADE_FLOWS[spec.title]
        if len(parts) != 2:
            raise MacroFileError(f"{spec.key}: a column is {title!r}")
        return (
            f"{flow}:{parts[1]}",
            f"{_FLOW_NAMES[flow]} {parts[1]}",
            unit.group(1),
        )
    flows = {name: flow for flow, name in _FLOW_NAMES.items()}
    if len(parts) != 3 or parts[1] not in flows:
        raise MacroFileError(f"{spec.key}: a column is {title!r}")
    prefix = f"{flows[parts[1]]}:hs"
    if parts[2] == HS_TOTAL:
        return f"{prefix}:total", f"{parts[1]} HS 總計", unit.group(1)
    section = _SECTION.fullmatch(parts[2])
    if section is None:
        if parts[2] == HS_REST or re.match(r"\d{2}、", parts[2]):
            return None
        raise MacroFileError(f"{spec.key}: a column is {title!r}")
    at = SECTIONS.index(section.group(1)) + 1
    return f"{prefix}:{at:02d}", f"{parts[1]} HS {parts[2]}", unit.group(1)


def parse_mof(spec: SourceFile, body: bytes) -> list[Observation]:
    """A 財政部 table: a month a row (the year's own row left out), a series a
    column.  Codes: ``exports:<貨品>``, ``imports:<貨品>`` and, by HS section,
    ``exports:hs:01`` to ``imports:hs:21`` with ``…:hs:total``."""

    head, rows = _table(spec, body)
    columns = [_trade_column(spec, title) for title in head[1:]]
    codes = [column[0] for column in columns if column is not None]
    if len(codes) != len(set(codes)):
        raise MacroFileError(f"{spec.key}: two columns of one name")
    if len(codes) != (expected := _TRADE_COLUMNS[spec.title]):
        raise MacroFileError(f"{spec.key}: {len(codes)} columns, not {expected}")
    out: list[Observation] = []
    for row in rows:
        if _YEAR_ROW.fullmatch(row[0].strip()):
            continue
        period = roc_month(row[0], spec.key)
        for column, cell in zip(columns, row[1:], strict=True):
            if column is not None:
                value = number(cell, f"{spec.key} {column[0]} {period}")
                out.append(Observation(*column, period, *value))
    return _checked(spec, out)


def parse_file(spec: SourceFile, body: bytes) -> list[Any]:
    if spec.source == ETF_SOURCE:
        return parse_etf(spec, body)
    return (parse_mof if spec.source == TRADE else parse_moea)(spec, body)


# --- fetch --------------------------------------------------------------------------


@dataclass(frozen=True)
class Answer:
    status: int
    body: bytes
    content_type: str = ""


def fetch_official(url: str) -> Answer:
    """One GET, no redirect followed; the status, body and content type."""

    import httpx

    if url not in _BY_URL:
        raise OfficialDataError(f"{url}: not one of the files of FILES")
    try:
        response = httpx.get(
            url,
            headers={"User-Agent": USER_AGENT},
            timeout=REQUEST_TIMEOUT_SECONDS,
            follow_redirects=False,
            verify=sources.official_tls_verify(url),
        )
    except httpx.HTTPError as exc:
        raise OfficialDataError(
            f"{url}: {sources.transport_failure_detail(exc)}"
        ) from exc
    return Answer(
        response.status_code, response.content, response.headers.get("content-type", "")
    )


def default_dir() -> Path:
    return Path(config.DATA_DIR) / "industry_macro"


def morning_wait_seconds(moment: datetime) -> float:
    """Seconds until the end of ``MORNING_QUIET``, 0 outside it."""

    local = taipei(moment)
    minute = local.hour * 60 + local.minute
    if not MORNING_QUIET[0] <= minute < MORNING_QUIET[1]:
        return 0.0
    return (MORNING_QUIET[1] - minute) * 60 - local.second


def read_manifest(folder: Path) -> dict[str, dict[str, Any]]:
    path = folder / "manifest.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _write_manifest(folder: Path, manifest: dict[str, dict[str, Any]]) -> None:
    text = json.dumps(manifest, ensure_ascii=False, indent=1, sort_keys=True)
    part = folder / "manifest.json.part"
    part.write_text(text + "\n", encoding="utf-8")
    part.replace(folder / "manifest.json")


def specs_of(keys: list[str] | None) -> list[SourceFile]:
    unknown = sorted(set(keys or ()) - set(FILE_KEYS))
    if unknown:
        raise Refused(f"unknown files {unknown}; the files are {', '.join(FILE_KEYS)}")
    return [spec for spec in FILES if not keys or spec.key in keys]


def fetch_files(
    folder: Path,
    *,
    files: list[str] | None = None,
    again: bool = False,
    max_requests: int | None = None,
    fetch: Callable[[str], Answer] = fetch_official,
    now: Callable[[], datetime] = utcnow,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """Each file of ``files`` (all by default) asked once and kept in ``folder``;
    one already there is not asked unless ``again``.  Opens no database."""

    if max_requests is not None and max_requests < 1:
        raise Refused("--max-requests must be 1 or more")
    specs = specs_of(files)
    folder.mkdir(parents=True, exist_ok=True)
    manifest = read_manifest(folder)
    pacer = Pacer(now, sleep, monotonic, REQUEST_INTERVAL_SECONDS)
    result: dict[str, Any] = {
        "dir": str(folder),
        "requests": 0,
        "fetched": [],
        "kept": [],
        "failed": [],
        "aborted": None,
    }
    failures = 0

    def log(status: int, size: int, url: str, error: str = "") -> None:
        stamp = taipei(now()).strftime("%Y-%m-%d %H:%M:%S")
        with (folder / "requests.log").open("a", encoding="utf-8") as handle:
            handle.write(f"{stamp} {status:03d} {size} {url} {error}".rstrip() + "\n")

    for spec in specs:
        entry = manifest.get(spec.key)
        path = folder / spec.key
        if not again and entry and entry["url"] == spec.url and path.exists():
            result["kept"].append(spec.key)
            continue
        if max_requests is not None and result["requests"] >= max_requests:
            result["aborted"] = f"--max-requests {max_requests} reached"
            break
        wait = morning_wait_seconds(now())
        if wait > 0:
            sleep(wait)
        pacer.before()
        result["requests"] += 1
        error = None
        try:
            answer = fetch(spec.url)
        except Exception as exc:  # the source's failure, never a crash
            error = str(exc).replace("\n", " ")
            log(0, 0, spec.url, error)
        else:
            log(answer.status, len(answer.body), spec.url)
            if answer.status != 200:
                error = f"answered {answer.status}"
            elif not 0 < len(answer.body) <= MAX_FILE_BYTES:
                error = f"answered {len(answer.body)} bytes"
        if error is not None:
            result["failed"].append({"file": spec.key, "error": error})
            failures += 1
            if failures >= ABORT_AFTER_FAILURES:
                result["aborted"] = f"{failures} failed requests in a row"
                break
            continue
        failures = 0
        part = folder / f"{spec.key}.part"
        part.write_bytes(answer.body)
        part.replace(path)
        manifest[spec.key] = {
            "url": spec.url,
            "fetched_at": taipei(now()).isoformat(timespec="seconds"),
            "bytes": len(answer.body),
            "sha256": hashlib.sha256(answer.body).hexdigest(),
            "content_type": answer.content_type,
        }
        _write_manifest(folder, manifest)
        result["fetched"].append(spec.key)
    result["status"] = "partial" if result["failed"] or result["aborted"] else "success"
    return result


# --- apply --------------------------------------------------------------------------

COUNTS = (
    "observations",
    "blank",
    "inserted",
    "revised",
    "same_day_changed",
    "unchanged",
    "older_than_stored",
    "dated",
    "pending_available",
)


def write_macro(
    db: Session,
    spec: SourceFile,
    observations: list[Observation],
    raw: RawPayload,
    vintage: date,
    sessions: Sessions,
) -> dict[str, int]:
    """Add what is new or changed as of ``vintage``; date what has become known."""

    table = IndustryMacroMonthly
    counts = dict.fromkeys(COUNTS, 0)
    codes = sorted({o.series_code for o in observations})
    latest: dict[tuple[str, str], Any] = {}
    earlier = db.scalar(
        select(func.min(table.vintage)).where(
            table.source == spec.source, table.series_code.in_(codes)
        )
    )
    for row in db.execute(
        select(
            table.id,
            table.series_code,
            table.period,
            table.value,
            table.value_status,
            table.vintage,
            table.available_date,
            table.available_rule,
        )
        .where(table.source == spec.source, table.series_code.in_(codes))
        .order_by(table.vintage)
    ):
        latest[(row.series_code, row.period)] = row
    new: list[dict[str, Any]] = []
    changed: list[dict[str, Any]] = []
    dated: list[dict[str, Any]] = []
    for obs in observations:
        counts["observations"] += 1
        counts["blank"] += obs.value_status == BLANK
        by_rule, rule_name = rule_of(spec.source, obs.period)
        old = latest.get((obs.series_code, obs.period))
        if old is not None and (old.value, old.value_status) == (
            obs.value,
            obs.value_status,
        ):
            counts["unchanged"] += 1
            if old.available_date is None:
                found = (
                    sessions.revised(by_rule, old.vintage)
                    if old.available_rule == REVISION_RULE
                    else sessions.after(by_rule)
                )
                if found is None:
                    counts["pending_available"] += 1
                else:
                    dated.append({"id": old.id, "available_date": found})
            continue
        if old is not None and vintage < old.vintage:
            # An older file read after a newer one changes nothing.
            counts["older_than_stored"] += 1
            continue
        if old is not None and vintage == old.vintage:
            # Two files of one day: the later read is the day's.
            changed.append(
                {
                    "id": old.id,
                    "value": obs.value,
                    "value_status": obs.value_status,
                    "raw_payload_id": raw.id,
                    "collected_at": raw.collected_at,
                }
            )
            continue
        if old is None and (earlier is None or earlier >= vintage):
            counts["inserted"] += 1
            available, rule = sessions.dated(by_rule, rule_name)
        else:
            counts["inserted" if old is None else "revised"] += 1
            available, rule = sessions.revised(by_rule, vintage), REVISION_RULE
        counts["pending_available"] += available is None
        new.append(
            {
                "source": spec.source,
                "series_code": obs.series_code,
                "series_name": obs.series_name,
                "unit": obs.unit,
                "period": obs.period,
                "value": obs.value,
                "value_status": obs.value_status,
                "vintage": vintage,
                "available_date": available,
                "available_rule": rule,
                "endpoint": spec.endpoint,
                "raw_payload_id": raw.id,
                "collected_at": raw.collected_at,
            }
        )
    if new:
        db.execute(insert(table), new)
    for batch in (changed, dated):
        if batch:
            db.execute(update(table), batch)
    counts["same_day_changed"], counts["dated"] = len(changed), len(dated)
    return counts


_BAR_VALUES = ("open", "high", "low", "close", "adj_close", "volume")


def write_etf(
    db: Session,
    symbol: str,
    bars: list[EtfBar],
    raw: RawPayload,
    vintage: date,
    sessions: Sessions,
) -> dict[str, int]:
    """The symbol's sessions as the file has them: one row a session, a changed
    value (the adjusted close after a dividend) rewritten in place."""

    table = CountryEtfDaily
    counts = dict.fromkeys(COUNTS, 0)
    stored = {
        row.trading_date: row
        for row in db.scalars(select(table).where(table.symbol == symbol))
    }
    new: list[dict[str, Any]] = []
    for bar in bars:
        counts["observations"] += 1
        values = {name: getattr(bar, name) for name in _BAR_VALUES}
        available, rule = sessions.dated(bar.trading_date, ETF_RULE)
        counts["pending_available"] += available is None
        old = stored.get(bar.trading_date)
        if old is None:
            counts["inserted"] += 1
            new.append(
                {
                    "symbol": symbol,
                    "trading_date": bar.trading_date,
                    **values,
                    "currency": "USD",
                    "available_date": available,
                    "available_rule": rule,
                    "source": ETF_SOURCE,
                    "raw_payload_id": raw.id,
                    "collected_at": raw.collected_at,
                }
            )
            continue
        if old.available_date is None and available is not None:
            old.available_date = available
            counts["dated"] += 1
        if values == {name: getattr(old, name) for name in _BAR_VALUES}:
            counts["unchanged"] += 1
        elif vintage < taipei(old.collected_at).date():
            counts["older_than_stored"] += 1
        else:
            for name, value in values.items():
                setattr(old, name, value)
            old.raw_payload_id, old.collected_at = raw.id, raw.collected_at
            counts["revised"] += 1
    if new:
        db.execute(insert(table), new)
    db.flush()
    return counts


def macro_summary(observations: list[Observation]) -> dict[str, dict[str, Any]]:
    """Each series' rows, blank cells, first and last month in the file."""

    out: dict[str, dict[str, Any]] = {}
    for obs in observations:
        entry = out.setdefault(
            obs.series_code,
            {"rows": 0, "blank": 0, "first": obs.period, "last": obs.period},
        )
        entry["rows"] += 1
        entry["blank"] += obs.value_status == BLANK
        entry["first"] = min(entry["first"], obs.period)
        entry["last"] = max(entry["last"], obs.period)
    return out


def etf_summary(days: dict[str, set[date]]) -> dict[str, dict[str, Any]]:
    """Each ETF's rows, first and last session, the sessions inside its span that
    another ETF has and it lacks, and the weekdays none of them has (the US
    holidays and closures, or days the source lacks for all)."""

    union = set().union(*days.values()) if days else set()
    out: dict[str, dict[str, Any]] = {}
    for symbol, own in sorted(days.items()):
        first, last = min(own), max(own)
        span = [first + timedelta(days=n) for n in range((last - first).days + 1)]
        absent = [d for d in span if d.weekday() < 5 and d not in own]
        out[symbol] = {
            "rows": len(own),
            "first": first.isoformat(),
            "last": last.isoformat(),
            "missing": [d.isoformat() for d in absent if d in union],
            "weekdays_without_any": dict(
                sorted(Counter(d.year for d in absent if d not in union).items())
            ),
        }
    return out


def _run(db: Session, spec: SourceFile, vintage: date) -> IngestionRun:
    key = REQUEST_KEY.format(key=spec.key, day=vintage.isoformat())
    run = db.scalar(select(IngestionRun).where(IngestionRun.request_key == key))
    if run is None:
        run = IngestionRun(
            run_type=RUN_TYPE,
            source=spec.source,
            run_date=vintage,
            status="running",
            request_key=key,
            data_as_of=vintage.isoformat(),
            metadata_json={},
        )
        db.add(run)
        db.flush()
    return run


def apply_files(
    db: Session, folder: Path, *, files: list[str] | None = None
) -> dict[str, Any]:
    """Write every fetched file of ``folder``; no request.  A file is one
    transaction: one that fails leaves nothing and the others go on."""

    present = inspect(db.get_bind())
    for table in (IndustryMacroMonthly, CountryEtfDaily):
        if not present.has_table(table.__tablename__):
            raise Refused(f"{table.__tablename__} is missing: run init-db first")
    specs = specs_of(files)
    manifest = read_manifest(folder)
    if not manifest:
        raise Refused(f"{folder} has no manifest.json: run fetch first")
    started = time.monotonic()
    sessions = Sessions(db)
    result: dict[str, Any] = {"files": {}, "failed": [], **dict.fromkeys(COUNTS, 0)}
    etf_days: dict[str, set[date]] = {}
    for spec in specs:
        try:
            entry = manifest.get(spec.key)
            if entry is None or entry["url"] != spec.url:
                raise MacroFileError("not fetched")
            body = (folder / spec.key).read_bytes()
            if hashlib.sha256(body).hexdigest() != entry["sha256"]:
                raise MacroFileError("the file is not its manifest's sha256")
            fetched_at = datetime.fromisoformat(entry["fetched_at"])
            vintage = taipei(fetched_at).date()
            parsed = parse_file(spec, body)
            run = _run(db, spec, vintage)
            raw = pipeline._upsert_raw_payload(
                db,
                run,
                sources.capture_payload(
                    spec.raw_source,
                    spec.url,
                    wrap_body(spec.url, body),
                    vintage.isoformat(),
                    collected_at=fetched_at,
                ),
            )
            if spec.source == ETF_SOURCE:
                counts = write_etf(db, spec.title, parsed, raw, vintage, sessions)
                etf_days[spec.title] = {bar.trading_date for bar in parsed}
                detail = {}
            else:
                counts = write_macro(db, spec, parsed, raw, vintage, sessions)
                detail = {"series": macro_summary(parsed)}
            wrote = sum(
                counts[name]
                for name in ("inserted", "revised", "same_day_changed", "dated")
            )
            if run.status != "success" or wrote:
                # A second run that writes nothing leaves the first one's counts.
                run.status = "success"
                run.records = wrote
                run.finished_at = utcnow()
                run.metadata_json = {
                    "raw_payload_id": raw.id,
                    "file_sha256": entry["sha256"],
                    "bytes": len(body),
                    "fetched_at": entry["fetched_at"],
                    **counts,
                }
            db.commit()
        except (OfficialDataError, OSError) as exc:
            db.rollback()
            result["failed"].append({"file": spec.key, "error": str(exc)})
            continue
        result["files"][spec.key] = {
            "vintage": vintage.isoformat(),
            "raw_payload_id": raw.id,
            **counts,
            **detail,
        }
        for name in COUNTS:
            result[name] += counts[name]
    if etf_days:
        result["etf"] = etf_summary(etf_days)
    result["changed"] = sum(
        result[name] for name in ("inserted", "revised", "same_day_changed", "dated")
    )
    result["requests"] = 0
    result["status"] = "partial" if result["failed"] else "success"
    result["duration_seconds"] = round(time.monotonic() - started, 1)
    return result


# --- the commands -------------------------------------------------------------------


def run_macro_fetch(
    folder: str | None = None,
    *,
    files: list[str] | None = None,
    again: bool = False,
    max_requests: int | None = None,
) -> dict[str, Any]:
    """``worker.cli industry-macro fetch``: files only, no database."""

    try:
        return fetch_files(
            Path(folder) if folder else default_dir(),
            files=files,
            again=again,
            max_requests=max_requests,
        )
    except Refused as exc:
        return {"status": "refused", "error": str(exc)}


def run_macro_apply(
    folder: str | None = None,
    *,
    files: list[str] | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """``worker.cli industry-macro apply``: refused off the research DB."""

    refused = research_refusal(db_path)
    if refused is not None:
        return {"status": "refused", "error": refused}
    from app.db import SessionLocal

    with SessionLocal() as db:
        try:
            return apply_files(
                db, Path(folder) if folder else default_dir(), files=files
            )
        except Refused as exc:
            db.rollback()
            return {"status": "refused", "error": str(exc)}
