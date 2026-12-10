"""投信基金持股：SITCA 基金投資明細 (Issue #1312).

The Securities Investment Trust & Consulting Association (投信投顧公會, SITCA) site
keeps two tables of the domestic funds' holdings (#1308 report 7445893982, #1
decision 7451426614): IN2629, each fund's top ten holdings of a month
(``top10_monthly``), and IN2630, each holding over 1% of a fund's net assets at
a quarter's end (``over1pct_quarterly``).  Both keep about five years and drop
the oldest period when a new one comes, so the raw of every answer is kept: it
is the only way to rebuild a period the site no longer has.

- **The form** (``parse_form``): an ASP.NET page.  A query is a POST of the
  page's hidden fields with 年月 (``ddlQ_YM``), the 類型 radio (``rbClass``) and
  the type (``ddlQ_Class``).  The first POST with another 年月 than the page's is
  taken as a change of 年月 and answers the default company's funds of every
  type (the radio echoes ``rbComid``), so a period starts with one POST that only
  switches (``kind`` switch), and every answer's echo of 年月, radio and type
  must be the query's (``check_echo``), else the unit fails and nothing of it is
  written.  The types of a period are its own dropdown's: a type it does not
  offer is ``not_offered``, never asked (asking gives a 404).
- **The table** (``parse_holdings``): a fund is a cell spanning its rows, then a
  合計 row; the monthly table has 名次.  The rows under each fund must be as many
  as its span, every fund must have its 合計, and the funds must be at least
  ``MIN_FUNDS`` of the type, else the answer is not trusted.  The 合計 rows are
  not stored.
- **Rows** (``fund_holdings``): one holding a row, the source's strings as
  written; ``line_no`` is its place under the fund (the monthly 名次 is kept in
  ``rank``).  A Taiwan code (``TW_KINDS``) gets the instrument whose bars hold
  the period's last day (the old board's before a transfer; the ranges of
  ``bar_exclusions.json``'s ``code_reuse`` get none); others, preferred shares and
  codes without one keep ``instrument_id`` NULL and are counted.
- **Dates** (``AVAILABLE_RULE``): the data of month M is known after the close
  of M+1's last session (``available_date``; the site gives no publication date).
  ``first_seen_at`` is when a run first saw the period in the site's dropdown:
  the real arrival for ``collect``, the run's own time for a ``backfill``.
- **Manifest**: one ``ingestion_runs`` row a period (``fund_holdings:<disclosure>:
  <YYYY-MM>``, its ``first_seen_at``) and one a period and type (``…:<type>``),
  so a stopped run resumes and ``collect`` asks only what is missing.
- **Requests**: ``REQUEST_INTERVAL_SECONDS`` apart; ``backfill`` and the command
  ``collect`` also wait out the daily's hours and the even hours (news), the daily
  step does not (it is the daily).  ``reread`` sends none: it writes the stored
  answers again, and copies those of ``--fallback-raw-dir`` (the other volume's
  raw) into this volume first, so either database can be rebuilt from the other.
"""

from __future__ import annotations

import calendar
import hashlib
import html
import json
import re
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator
from urllib.parse import urlsplit

import httpx
from sqlalchemy import func, inspect, select
from sqlalchemy.orm import Session

from app.clock import utcnow
from app.models import (
    FundHolding,
    IngestionRun,
    Instrument,
    MarketBar,
    RawPayload,
    TradingCalendarDay,
)
from app.raw_paths import (
    GZIP_SUFFIX,
    payload_file,
    raw_file_exists,
    read_raw_file,
)
from app.trading_calendar import CALENDAR_EXCHANGE
from worker import bounded_http, pipeline, sources, t05st02_raw
from worker.sources import OfficialDataError
from worker.tip_notices import seconds_to_window_end

SOURCE = "sitca_fund_holdings"
RAW_SOURCE = "sitca"  # raw_payloads.source and the raw directory
RAW_FORMAT = "sitca_form_v1"
RUN_TYPE = "fund_holdings"
REQUEST_KEY = "fund_holdings:{disclosure}:{period}"
UNIT_KEY = REQUEST_KEY + ":{fund_type}"
FORM = "ctl00$ContentPlaceHolder1$"
USER_AGENT = "taiwan-stock-research/0.1"
TIMEOUT_SECONDS = 240.0
# The daily step's limits (review of PR #1320).  httpx's timeout bounds each
# read on its own, so a site that sends a little at a time keeps one request
# going as long as it likes; the daily's requests are capped from connect to
# the last byte (a 5.4 MB AA2 quarterly answer took 10~50 s, #1308), and the
# step sends no request after STEP_SECONDS: what is left goes to the next
# daily.  The CLI's commands keep TIMEOUT_SECONDS per read and no step limit.
ATTEMPT_SECONDS = 150.0
STEP_SECONDS = 15 * 60.0
REQUEST_INTERVAL_SECONDS = 3.5
ABORT_AFTER_FAILURES = 3
MAX_LISTED = 20
AVAILABLE_RULE = "next_month_last_session_v1"
# The types with Taiwan holdings (#1308 report 7445893982; AH13 holds 2330,
# #1312 question 7451575092).  AA1 comes first: every period offers it, so the
# switch to a period always asks a value of the page's dropdown.
FUND_TYPES = ("AA1", "AA2", "AB1", "AB2", "AH11", "AH13", "AI1", "AJ1", "AL11")
# The fewest funds an answer of the type may list: the answer to a change of
# 年月 lists one company's (16 in 2021-12).  AC-2 checks 120 on the results.
MIN_FUNDS = {"AA1": 100}
TW_KINDS = ("國內上市", "國內上櫃", "國內興櫃")
INSTRUMENT_TYPES = ("stock", "ipo", "etf")
# A holding up to this many days outside an instrument's bars still goes to it
# when no instrument's bars hold the period's last day.
SLACK_DAYS = 7


@dataclass(frozen=True)
class Disclosure:
    key: str  # the CLI's name
    name: str  # fund_holdings.disclosure
    page: str
    url: str
    ranked: bool


DISCLOSURES = {
    "monthly": Disclosure(
        "monthly",
        "top10_monthly",
        "IN2629",
        "https://www.sitca.org.tw/ROC/Industry/IN2629.aspx?pid=IN22601_04",
        True,
    ),
    "quarterly": Disclosure(
        "quarterly",
        "over1pct_quarterly",
        "IN2630",
        "https://www.sitca.org.tw/ROC/Industry/IN2630.aspx?pid=IN22601_05",
        False,
    ),
}
BY_NAME = {item.name: item for item in DISCLOSURES.values()}


class FundHoldingsError(OfficialDataError):
    """An answer that cannot be trusted; nothing of its unit is written."""


# --- the page ----------------------------------------------------------------------

_HIDDEN = re.compile(
    r'<input type="hidden" name="([^"]+)" id="[^"]*" value="([^"]*)"', re.I
)
_SELECT = re.compile(r'<select[^>]*name="([^"]+)"[^>]*>(.*?)</select>', re.S | re.I)
_OPTION = re.compile(r'<option([^>]*)value="([^"]*)"', re.I)
_RADIO = re.compile(r"<input[^>]*>", re.I)
_PERIOD = re.compile(r"^(\d{4})(\d{2})$")


@dataclass(frozen=True)
class Form:
    hidden: dict[str, str]
    periods: tuple[str, ...]  # YYYY-MM, as the dropdown lists them
    period: str | None  # the selected one
    radio: str | None
    fund_type: str | None
    fund_types: tuple[str, ...]


def _period(value: str) -> str:
    match = _PERIOD.match(value)
    if not match:
        raise FundHoldingsError(f"年月 {value!r} is not YYYYMM")
    return f"{match.group(1)}-{match.group(2)}"


def form_value(period: str) -> str:
    return period.replace("-", "")


def parse_form(page: str) -> Form:
    """The page's hidden fields, dropdowns and radio; raise when it has no form."""

    hidden = {name: html.unescape(value) for name, value in _HIDDEN.findall(page)}
    selects: dict[str, tuple[list[str], str | None]] = {}
    for name, body in _SELECT.findall(page):
        values, chosen = [], None
        for attributes, value in _OPTION.findall(body):
            values.append(value)
            if "selected" in attributes:
                chosen = value
        selects[name.removeprefix(FORM)] = (values, chosen)
    radio = None
    for tag in _RADIO.findall(page):
        if f'name="{FORM}rdo1"' in tag and "checked" in tag:
            match = re.search(r'value="([^"]*)"', tag)
            radio = match.group(1) if match else None
    if "__VIEWSTATE" not in hidden or "ddlQ_YM" not in selects:
        raise FundHoldingsError("the page has no query form")
    periods, chosen = selects["ddlQ_YM"]
    types, fund_type = selects.get("ddlQ_Class", ([], None))
    return Form(
        hidden=hidden,
        periods=tuple(_period(value) for value in periods),
        period=_period(chosen) if chosen else None,
        radio=radio,
        fund_type=fund_type,
        fund_types=tuple(types),
    )


def query_fields(form: Form, period: str, fund_type: str) -> dict[str, str]:
    """The POST of a query by type: the page's hidden fields and the three choices."""

    return {
        **form.hidden,
        f"{FORM}ddlQ_YM": form_value(period),
        f"{FORM}rdo1": "rbClass",
        f"{FORM}ddlQ_Class": fund_type,
        f"{FORM}BtnQuery": "查詢",
    }


def check_echo(form: Form, period: str, fund_type: str) -> None:
    """Raise unless the answer says it is the query by type of PERIOD and FUND_TYPE."""

    echoed = (form.period, form.radio, form.fund_type)
    if echoed != (period, "rbClass", fund_type):
        raise FundHoldingsError(
            f"the answer is not {period} {fund_type} by type: "
            f"年月 {form.period!r}, radio {form.radio!r}, type {form.fund_type!r}"
        )


# --- the table ---------------------------------------------------------------------

_ROW = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S | re.I)
_CELL = re.compile(r"<t[dh]([^>]*)>(.*?)</t[dh]>", re.S | re.I)
_SPAN = re.compile(r"rowspan\s*=\s*['\"]?(\d+)", re.I)
_TAG = re.compile(r"<[^>]+>")
_NUMBER = re.compile(r"^-?\d+(?:\.\d+)?$")
TOTAL = "合計"
HEADER = "基金名稱"
# The columns after 基金名稱 (and 名次): the rest are 擔保機構, 次順位債券,
# 受益權單位數, kept only in the raw.
COLUMNS = ("標的種類", "標的代號", "標的名稱", "金額")
LAST_COLUMN = "占基金淨資產價值之比例(%)"
# Each row's % is rounded to 0.01: the rows may miss the 合計 by that much each.
TOTAL_TOLERANCE = 0.01


@dataclass(frozen=True)
class Holding:
    line_no: int
    rank: int | None
    asset_kind: str
    security_code: str
    security_name: str
    amount: float | None
    nav_pct: float | None


@dataclass
class Fund:
    name: str
    holdings: list[Holding] = field(default_factory=list)
    total_pct: float | None = None


def _text(cell: str) -> str:
    return " ".join(html.unescape(_TAG.sub("", cell)).replace("\xa0", " ").split())


def _name(cell: str) -> str:
    # A fund's name may carry a note after a <br>: kept, without the break.
    return "".join(
        html.unescape(_TAG.sub("", re.sub(r"<br\s*/?>", "", cell, flags=re.I))).split()
    )


def parse_number(text: str, what: str) -> float | None:
    value = text.replace(",", "").strip()
    if not value:
        return None
    if not _NUMBER.match(value):
        raise FundHoldingsError(f"{what} {text!r} is not a number")
    return float(value)


def parse_holdings(page: str, disclosure: Disclosure) -> list[Fund]:
    """The funds of one answer, each with its rows; raise when the table does not read."""

    start = page.find(f">{HEADER}<")
    if start < 0:
        raise FundHoldingsError("the answer has no holdings table")
    end = page.find("</table>", start)
    if end < 0:
        raise FundHoldingsError("the holdings table does not end")
    rows = _ROW.findall(page[page.rfind("<tr", 0, start) : end])
    header = [_text(cell) for _, cell in _CELL.findall(rows[0])]
    expected = [HEADER, *(["名次"] if disclosure.ranked else []), *COLUMNS]
    flat = [name.replace(" ", "") for name in header]
    if [name.split("或")[0] for name in flat[: len(expected)]] != expected or flat[
        -1
    ] != LAST_COLUMN:
        raise FundHoldingsError(f"the columns changed: {header!r}")
    width = len(header) - 1  # a row under a fund, without the fund's cell
    funds: list[Fund] = []
    left = 0  # rows still under the open fund
    for row in rows[1:]:
        cells = _CELL.findall(row)
        texts = [_text(cell) for _, cell in cells]
        if texts and texts[0] == TOTAL:
            if not funds or left or funds[-1].total_pct is not None:
                after = funds[-1].name if funds else "the header"
                raise FundHoldingsError(f"a 合計 row out of place after {after}")
            if len(texts) != 2:
                raise FundHoldingsError(f"a 合計 row of {len(texts)} cells")
            funds[-1].total_pct = parse_number(texts[1], "合計")
            continue
        if left == 0:
            if len(cells) != width + 1:
                raise FundHoldingsError(f"a fund's first row of {len(cells)} cells")
            if funds and funds[-1].total_pct is None:
                raise FundHoldingsError(f"{funds[-1].name}: no 合計 row")
            attributes, cell = cells[0]
            span = _SPAN.search(attributes)
            left = int(span.group(1)) if span else 1
            name = _name(cell)
            if not name or left < 1:
                raise FundHoldingsError(f"a fund without a name or rows: {texts!r}")
            funds.append(Fund(name))
            texts = texts[1:]
        elif len(cells) != width:
            raise FundHoldingsError(f"{funds[-1].name}: a row of {len(cells)} cells")
        fund = funds[-1]
        rank = None
        if disclosure.ranked:
            rank_text, texts = texts[0], texts[1:]
            if not rank_text.isdigit():
                raise FundHoldingsError(f"{fund.name}: 名次 {rank_text!r}")
            rank = int(rank_text)
        kind, code, security, amount = texts[:4]
        if not kind:
            raise FundHoldingsError(f"{fund.name}: a row without 標的種類")
        fund.holdings.append(
            Holding(
                line_no=len(fund.holdings) + 1,
                rank=rank,
                asset_kind=kind,
                security_code=code,
                security_name=security,
                amount=parse_number(amount, f"{fund.name} 金額"),
                nav_pct=parse_number(texts[-1], f"{fund.name} 比例"),
            )
        )
        left -= 1
    if left or (funds and funds[-1].total_pct is None):
        raise FundHoldingsError("the table ends inside a fund")
    for fund in funds:
        listed = sum(item.nav_pct or 0.0 for item in fund.holdings)
        allowed = TOTAL_TOLERANCE * (len(fund.holdings) + 1)
        if fund.total_pct is not None and abs(listed - fund.total_pct) > allowed:
            raise FundHoldingsError(
                f"{fund.name}: the rows add to {listed:.2f}%, 合計 {fund.total_pct}%"
            )
    names = Counter(fund.name for fund in funds)
    twice = [name for name, count in names.items() if count > 1]
    if twice:
        raise FundHoldingsError(f"a fund listed twice: {twice[:3]}")
    return funds


def check_answer(page: str, disclosure: Disclosure, period: str, fund_type: str):
    """The form and funds of a query's answer; raise unless it is the query's."""

    form = parse_form(page)
    check_echo(form, period, fund_type)
    funds = parse_holdings(page, disclosure)
    least = MIN_FUNDS.get(fund_type, 0)
    if len(funds) < least:
        raise FundHoldingsError(
            f"{period} {fund_type}: {len(funds)} funds, fewer than {least}"
        )
    return form, funds


# --- instruments and dates ---------------------------------------------------------


class Matcher(t05st02_raw.Matcher):
    """Code and date to an instrument: ``t05st02_raw.Matcher``'s rule, ETFs too
    (funds hold ETFs)."""

    def __init__(
        self,
        db: Session,
        reuse: Iterable[t05st02_raw.Reuse],
        *,
        slack_days: int = SLACK_DAYS,
    ) -> None:
        self.slack_days = slack_days
        self.spans = defaultdict(list)
        for instrument_id, exchange, symbol, first, last in db.execute(
            select(
                Instrument.id,
                Instrument.exchange,
                Instrument.symbol,
                func.min(MarketBar.trading_date),
                func.max(MarketBar.trading_date),
            )
            .join(MarketBar, MarketBar.instrument_id == Instrument.id)
            .where(Instrument.instrument_type.in_(INSTRUMENT_TYPES))
            .group_by(Instrument.id)
        ):
            self.spans[symbol].append(
                t05st02_raw.Span(
                    instrument_id,
                    exchange,
                    t05st02_raw.as_day(first),
                    t05st02_raw.as_day(last),
                )
            )
        self.reuse = defaultdict(list)
        for item in reuse:
            for span in self.spans.get(item.symbol, []):
                if span.exchange == item.exchange and span.first <= (
                    item.old_company_last
                ):
                    self.reuse[span.instrument_id].append(
                        (item.first or date.min, item.last)
                    )


def month_end(period: str) -> date:
    year, month = (int(part) for part in period.split("-"))
    return date(year, month, calendar.monthrange(year, month)[1])


def available_date(db: Session, period: str) -> date | None:
    """The last session of the month after PERIOD (``AVAILABLE_RULE``), or None.

    When the database has bars after that month, the month's last bar date;
    else the official holiday schedule's last weekday of the month not closed;
    None when neither can tell (the year unpublished, a row ``unknown``), and a
    later ``collect`` fills it.
    """

    end = month_end(period)
    first = end + timedelta(days=1)
    last = month_end(first.strftime("%Y-%m"))
    later = db.scalar(
        select(MarketBar.trading_date).where(MarketBar.trading_date > last).limit(1)
    )
    if later is not None:
        found = db.scalar(
            select(func.max(MarketBar.trading_date)).where(
                MarketBar.trading_date >= first, MarketBar.trading_date <= last
            )
        )
        return t05st02_raw.as_day(found) if found is not None else None
    published = db.scalar(
        select(func.count())
        .select_from(TradingCalendarDay)
        .where(
            TradingCalendarDay.exchange == CALENDAR_EXCHANGE,
            TradingCalendarDay.year == last.year,
        )
    )
    if not published:
        return None
    kinds = dict(
        db.execute(
            select(TradingCalendarDay.calendar_date, TradingCalendarDay.kind).where(
                TradingCalendarDay.exchange == CALENDAR_EXCHANGE,
                TradingCalendarDay.calendar_date >= first,
                TradingCalendarDay.calendar_date <= last,
            )
        ).all()
    )
    day = last
    while day >= first:
        kind = kinds.get(day)
        if day.weekday() < 5 and kind != "closed":
            return None if kind == "unknown" else day
        day -= timedelta(days=1)
    return None


# --- rows --------------------------------------------------------------------------

_ROW_FIELDS = (
    "rank",
    "asset_kind",
    "security_code",
    "security_name",
    "instrument_id",
    "amount",
    "nav_pct",
    "available_date",
    "available_rule",
    "first_seen_at",
    "collected_at",
    "raw_payload_id",
    "source",
)


@dataclass
class Unit:
    """What one query's answer brings: a period and type of a disclosure."""

    disclosure: Disclosure
    period: str
    fund_type: str

    @property
    def key(self) -> str:
        return UNIT_KEY.format(
            disclosure=self.disclosure.name,
            period=self.period,
            fund_type=self.fund_type,
        )


def write_unit(
    db: Session,
    unit: Unit,
    funds: list[Fund],
    raw: RawPayload,
    *,
    first_seen_at: datetime,
    matcher: Matcher,
    available: date | None,
) -> dict[str, Any]:
    """Make the unit's rows the answer's: insert, update, remove; a row's
    ``first_seen_at`` never moves later."""

    held = {
        (row.fund_name, row.line_no): row
        for row in db.scalars(
            select(FundHolding).where(
                FundHolding.period == unit.period,
                FundHolding.disclosure == unit.disclosure.name,
                FundHolding.fund_type == unit.fund_type,
            )
        )
    }
    day = month_end(unit.period)
    counts: Counter[str] = Counter()
    unmatched: Counter[str] = Counter()
    seen = set()
    for fund in funds:
        for item in fund.holdings:
            instrument_id, how = None, "not_taiwan"
            if item.asset_kind in TW_KINDS:
                instrument_id, how = matcher.match(item.security_code, day)
                counts["taiwan_rows"] += 1
                counts[how] += 1
                if instrument_id is None:
                    unmatched[item.security_code] += 1
            key = (fund.name, item.line_no)
            seen.add(key)
            row = held.get(key)
            first = first_seen_at
            if row is not None and row.first_seen_at is not None:
                first = min(first, row.first_seen_at)
            fields = {
                "rank": item.rank,
                "asset_kind": item.asset_kind,
                "security_code": item.security_code,
                "security_name": item.security_name,
                "instrument_id": instrument_id,
                "amount": item.amount,
                "nav_pct": item.nav_pct,
                "available_date": available,
                "available_rule": AVAILABLE_RULE,
                "first_seen_at": first,
                "collected_at": raw.collected_at,
                "raw_payload_id": raw.id,
                "source": SOURCE,
            }
            if row is None:
                db.add(
                    FundHolding(
                        period=unit.period,
                        disclosure=unit.disclosure.name,
                        fund_type=unit.fund_type,
                        fund_name=fund.name,
                        line_no=item.line_no,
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
    for key, row in held.items():
        if key not in seen:
            db.delete(row)
            counts["removed"] += 1
    return {
        "funds": len(funds),
        "rows": sum(len(fund.holdings) for fund in funds),
        "taiwan_rows": counts["taiwan_rows"],
        "matched": counts["matched"],
        "unmatched": counts["unmatched"],
        "ambiguous": counts["ambiguous"],
        "code_reuse": counts["code_reuse"],
        "unmatched_codes": sorted(unmatched)[:MAX_LISTED],
        **{k: counts[k] for k in ("inserted", "updated", "removed", "unchanged")},
    }


def refresh_available(db: Session) -> int:
    """Fill ``available_date`` where it was NULL and can now be told."""

    periods = db.scalars(
        select(FundHolding.period)
        .where(FundHolding.available_date.is_(None))
        .distinct()
    ).all()
    filled = 0
    for period in periods:
        day = available_date(db, period)
        if day is None:
            continue
        for row in db.scalars(
            select(FundHolding).where(
                FundHolding.period == period, FundHolding.available_date.is_(None)
            )
        ):
            row.available_date = day
            filled += 1
    return filled


# --- the manifest ------------------------------------------------------------------

DONE = ("success", "not_offered")


def _run(db: Session, key: str, period: str) -> IngestionRun:
    run = db.scalar(select(IngestionRun).where(IngestionRun.request_key == key))
    if run is None:
        run = IngestionRun(
            run_type=RUN_TYPE,
            source=SOURCE,
            run_date=month_end(period),
            status="running",
            request_key=key,
            data_as_of=period,
            metadata_json={},
        )
        db.add(run)
        db.flush()
    return run


def period_key(disclosure: Disclosure, period: str) -> str:
    return REQUEST_KEY.format(disclosure=disclosure.name, period=period)


def period_run(
    db: Session, disclosure: Disclosure, period: str, seen: datetime
) -> IngestionRun:
    """The period's run; its ``first_seen_at`` is the earliest of the runs'."""

    run = _run(db, period_key(disclosure, period), period)
    metadata = dict(run.metadata_json or {})
    stored = metadata.get("first_seen_at")
    if stored is None or datetime.fromisoformat(stored) > seen:
        metadata["first_seen_at"] = seen.isoformat()
    metadata.setdefault("disclosure", disclosure.name)
    run.metadata_json = metadata
    return run


def first_seen(run: IngestionRun) -> datetime:
    return datetime.fromisoformat(run.metadata_json["first_seen_at"])


def unit_statuses(db: Session, disclosure: Disclosure, period: str) -> dict[str, str]:
    prefix = period_key(disclosure, period) + ":"
    return {
        run.request_key.removeprefix(prefix): run.status
        for run in db.scalars(
            select(IngestionRun).where(IngestionRun.request_key.like(prefix + "%"))
        )
    }


def period_complete(db: Session, disclosure: Disclosure, period: str) -> bool:
    statuses = unit_statuses(db, disclosure, period)
    return all(statuses.get(fund_type) in DONE for fund_type in FUND_TYPES)


def known_periods(db: Session, disclosure: Disclosure) -> list[str]:
    prefix = REQUEST_KEY.format(disclosure=disclosure.name, period="")
    keys = db.scalars(
        select(IngestionRun.request_key).where(
            IngestionRun.run_type == RUN_TYPE,
            IngestionRun.request_key.like(prefix + "%"),
        )
    ).all()
    return sorted({key.removeprefix(prefix).split(":")[0] for key in keys})


def _close_period(db: Session, run: IngestionRun, disclosure: Disclosure, period: str):
    statuses = unit_statuses(db, disclosure, period)
    complete = all(statuses.get(t) in DONE for t in FUND_TYPES)
    run.status = "success" if complete else "partial"
    run.records = int(
        db.scalar(
            select(func.count())
            .select_from(FundHolding)
            .where(
                FundHolding.period == period,
                FundHolding.disclosure == disclosure.name,
            )
        )
        or 0
    )
    run.finished_at = utcnow()
    run.metadata_json = {
        **(run.metadata_json or {}),
        "types": {t: statuses.get(t, "missing") for t in FUND_TYPES},
    }


# --- the raw -----------------------------------------------------------------------


def wrap_answer(
    *,
    kind: str,
    disclosure: Disclosure,
    url: str,
    fields: dict[str, str],
    period: str,
    fund_type: str,
    fetched_at: datetime,
    first_seen_at: datetime,
    status: int,
    page: str,
) -> dict[str, Any]:
    """The raw of a POST: the page as answered and what was asked (no hidden fields)."""

    return {
        "format": RAW_FORMAT,
        "kind": kind,
        "disclosure": disclosure.name,
        "url": url,
        "form": {k: v for k, v in fields.items() if not k.startswith("__")},
        "period": period,
        "fund_type": fund_type,
        "fetched_at": fetched_at.isoformat(),
        "first_seen_at": first_seen_at.isoformat(),
        "status": status,
        "html": page,
    }


def _store(
    db: Session, run: IngestionRun, wrapper: dict[str, Any], fetched: datetime
) -> RawPayload:
    captured = sources.capture_payload(
        RAW_SOURCE,
        wrapper["url"],
        wrapper,
        wrapper["period"],
        collected_at=fetched,
    )
    return pipeline._upsert_raw_payload(db, run, captured)


# --- requests ----------------------------------------------------------------------

Fetch = Callable[[str, str, dict[str, str] | None], tuple[int, str]]


class Client:
    """One cookie session to the site: ``(method, url, fields) -> (status, page)``.

    With ``attempt_seconds`` each request, connect to last byte, takes at most
    that long and none goes past ``deadline`` (``time.monotonic``):
    ``worker.bounded_http`` closes it and raises ``AttemptTimeout`` (a failed
    request) or ``DeadlineReached``.
    """

    def __init__(
        self, attempt_seconds: float | None = None, deadline: float | None = None
    ) -> None:
        self.attempt_seconds, self.deadline = attempt_seconds, deadline
        self.cookies = httpx.Cookies()
        self.http = httpx.Client(
            headers={"User-Agent": USER_AGENT},
            timeout=TIMEOUT_SECONDS,
            follow_redirects=False,
        )

    def __call__(
        self, method: str, url: str, fields: dict[str, str] | None = None
    ) -> tuple[int, str]:
        if self.attempt_seconds is not None:
            return self._bounded(method, url, fields)
        if method == "POST":
            response = self.http.post(url, data=fields)
        else:
            response = self.http.get(url)
        return response.status_code, response.text

    def _bounded(
        self, method: str, url: str, fields: dict[str, str] | None
    ) -> tuple[int, str]:
        assert self.attempt_seconds is not None
        limit = bounded_http.attempt_limit(url, self.attempt_seconds, self.deadline)
        headers = {"User-Agent": USER_AGENT}
        if self.cookies:
            headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        response = bounded_http.request(
            method,
            url,
            limit_seconds=limit,
            headers=headers,
            data=fields if method == "POST" else None,
        )
        self.cookies.extract_cookies(response)
        return response.status_code, response.text

    def close(self) -> None:
        self.http.close()


class Pacer:
    """``REQUEST_INTERVAL_SECONDS`` between two requests to a host; with
    ``quiet``, none in the daily's hours nor near an even hour (news)."""

    def __init__(
        self,
        now: Callable[[], datetime],
        sleep: Callable[[float], None],
        monotonic: Callable[[], float],
        *,
        quiet: bool,
        interval: float = REQUEST_INTERVAL_SECONDS,
    ) -> None:
        self.now, self.sleep, self.monotonic = now, sleep, monotonic
        self.quiet, self.interval = quiet, interval
        self.last: dict[str, float] = {}
        self.waited = 0.0

    def before(self, url: str) -> None:
        while self.quiet:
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


class Aborted(Exception):
    pass


class OutOfTime(Aborted):
    """The step's time is used up: no more requests; not a failed request."""

    def __str__(self) -> str:
        return f"{OUT_OF_TIME}: {super().__str__()}"


OUT_OF_TIME = "out of time"


@dataclass
class Context:
    db: Session
    fetch: Fetch
    pacer: Pacer
    now: Callable[[], datetime]
    deadline: float | None = None  # pacer.monotonic(); no request after it
    counts: Counter[str] = field(default_factory=Counter)
    forms: dict[str, Form | None] = field(default_factory=dict)
    failures_in_a_row: int = 0
    failed: list[dict[str, str]] = field(default_factory=list)
    periods: list[dict[str, Any]] = field(default_factory=list)
    available: dict[str, date | None] = field(default_factory=dict)
    _matcher: Matcher | None = None

    @property
    def matcher(self) -> Matcher:
        # Built when a unit is written: a night with no new period skips it.
        if self._matcher is None:
            self._matcher = Matcher(self.db, t05st02_raw.load_reuse())
        return self._matcher

    def _check_time(self, url: str) -> None:
        if self.deadline is not None and self.pacer.monotonic() >= self.deadline:
            raise OutOfTime(f"the step's time is used up before {url}")

    def request(
        self, method: str, url: str, fields: dict[str, str] | None = None
    ) -> str:
        self._check_time(url)
        self.pacer.before(url)
        self._check_time(url)
        self.counts["requests"] += 1
        try:
            status, page = self.fetch(method, url, fields)
        except bounded_http.DeadlineReached as exc:
            raise OutOfTime(str(exc)) from exc
        except Exception as exc:  # the source's failure, never a crash
            self._failure()
            raise FundHoldingsError(f"{method} {url} failed: {exc}") from exc
        if status != 200:
            self._failure()
            raise FundHoldingsError(f"{method} {url} answered {status}")
        self.failures_in_a_row = 0
        return page

    def _failure(self) -> None:
        self.failures_in_a_row += 1
        if self.failures_in_a_row >= ABORT_AFTER_FAILURES:
            raise Aborted(f"{ABORT_AFTER_FAILURES} failed requests in a row")

    def form(self, disclosure: Disclosure) -> Form:
        form = self.forms.get(disclosure.key)
        if form is None:
            form = parse_form(self.request("GET", disclosure.url))
            self.forms[disclosure.key] = form
        return form

    def available_for(self, period: str) -> date | None:
        if period not in self.available:
            self.available[period] = available_date(self.db, period)
        return self.available[period]

    def fail(self, unit: Unit, error: str) -> None:
        self.counts["failed"] += 1
        if len(self.failed) < MAX_LISTED:
            self.failed.append(
                {
                    "disclosure": unit.disclosure.name,
                    "period": unit.period,
                    "fund_type": unit.fund_type,
                    "error": error,
                }
            )


def _post(
    ctx: Context,
    run: IngestionRun,
    kind: str,
    unit: Unit,
    fields: dict[str, str],
    seen: datetime,
) -> tuple[str, RawPayload]:
    fetched = ctx.now()
    page = ctx.request("POST", unit.disclosure.url, fields)
    wrapper = wrap_answer(
        kind=kind,
        disclosure=unit.disclosure,
        url=unit.disclosure.url,
        fields=fields,
        period=unit.period,
        fund_type=unit.fund_type,
        fetched_at=fetched,
        first_seen_at=seen,
        status=200,
        page=page,
    )
    raw = _store(ctx.db, run, wrapper, fetched)
    ctx.db.commit()
    return page, raw


def _switch(ctx: Context, prun: IngestionRun, unit: Unit, seen: datetime) -> Form:
    """One POST that makes the page's 年月 the unit's (its answer is not used)."""

    form = ctx.form(unit.disclosure)
    asked = "AA1" if "AA1" in form.fund_types else form.fund_types[0]
    fields = query_fields(form, unit.period, asked)
    ctx.counts["switches"] += 1
    page, _ = _post(
        ctx, prun, "switch", Unit(unit.disclosure, unit.period, asked), fields, seen
    )
    form = parse_form(page)
    ctx.forms[unit.disclosure.key] = form
    if form.period != unit.period:
        raise FundHoldingsError(
            f"the page stayed on 年月 {form.period!r} after a switch to {unit.period}"
        )
    return form


def fetch_period(
    ctx: Context, disclosure: Disclosure, period: str, seen: datetime
) -> dict[str, Any]:
    """Ask every type of PERIOD not done yet; each answer is written or failed alone."""

    db = ctx.db
    prun = period_run(db, disclosure, period, seen)
    db.commit()
    seen = first_seen(prun)
    statuses = unit_statuses(db, disclosure, period)
    summary: dict[str, Any] = {
        "disclosure": disclosure.name,
        "period": period,
        "first_seen_at": seen.isoformat(),
        "types": {},
    }
    for fund_type in FUND_TYPES:
        unit = Unit(disclosure, period, fund_type)
        if statuses.get(fund_type) in DONE:
            summary["types"][fund_type] = statuses[fund_type]
            continue
        run = _run(db, unit.key, period)
        raw = None
        try:
            form = ctx.form(disclosure)
            if form.period != period:
                form = _switch(ctx, prun, unit, seen)
            if fund_type not in form.fund_types:
                run.status = "not_offered"
                run.error = None
                run.records = 0
                run.finished_at = utcnow()
                run.metadata_json = {"offered": list(form.fund_types)}
                db.commit()
                ctx.counts["not_offered"] += 1
                summary["types"][fund_type] = "not_offered"
                continue
            fields = query_fields(form, period, fund_type)
            page, raw = _post(ctx, run, "query", unit, fields, seen)
            try:
                ctx.forms[disclosure.key] = parse_form(page)
            except FundHoldingsError:
                ctx.forms[disclosure.key] = None
            _, funds = check_answer(page, disclosure, period, fund_type)
            written = write_unit(
                db,
                unit,
                funds,
                raw,
                first_seen_at=seen,
                matcher=ctx.matcher,
                available=ctx.available_for(period),
            )
        except FundHoldingsError as exc:
            db.rollback()
            run = _run(db, unit.key, period)
            run.status = "failed"
            run.error = str(exc)
            run.finished_at = utcnow()
            run.metadata_json = {
                "error": str(exc),
                "raw_payload_id": raw.id if raw is not None else None,
            }
            db.commit()
            ctx.fail(unit, str(exc))
            summary["types"][fund_type] = "failed"
            continue
        run.status = "success"
        run.error = None
        run.records = written["rows"]
        run.finished_at = utcnow()
        run.metadata_json = {"raw_payload_id": raw.id, "source": SOURCE, **written}
        db.commit()
        ctx.counts["success"] += 1
        for key in ("funds", "rows", "taiwan_rows", "matched", "unmatched"):
            ctx.counts[key] += written[key]
        for key in ("inserted", "updated", "removed", "unchanged"):
            ctx.counts[key] += written[key]
        summary["types"][fund_type] = {
            k: written[k]
            for k in ("funds", "rows", "taiwan_rows", "unmatched", "unmatched_codes")
        }
    _close_period(db, prun, disclosure, period)
    db.commit()
    summary["status"] = prun.status
    ctx.periods.append(summary)
    return summary


# --- the commands ------------------------------------------------------------------


def require_table(db: Session) -> None:
    if not inspect(db.get_bind()).has_table(FundHolding.__tablename__):
        raise ValueError("fund_holdings is missing: run init-db first")


def _disclosures(names: Iterable[str] | None) -> list[Disclosure]:
    chosen = list(names or DISCLOSURES)
    unknown = [name for name in chosen if name not in DISCLOSURES]
    if unknown:
        raise ValueError(f"unknown disclosure {unknown[0]!r}")
    # The quarterly table first: the fewer requests, the main one (#1308).
    return [DISCLOSURES[name] for name in ("quarterly", "monthly") if name in chosen]


def _context(
    db: Session,
    fetch: Fetch,
    now: Callable[[], datetime],
    sleep: Callable[[float], None],
    monotonic: Callable[[], float],
    quiet: bool,
    deadline: float | None = None,
) -> Context:
    return Context(
        db=db,
        fetch=fetch,
        pacer=Pacer(now, sleep, monotonic, quiet=quiet),
        now=now,
        deadline=deadline,
    )


def _result(ctx: Context, started: float, aborted: str | None, **extra) -> dict:
    counts = ctx.counts
    return {
        "status": "partial" if counts["failed"] or aborted else "success",
        **extra,
        "records": counts["rows"],
        "requests": counts["requests"],
        "switches": counts["switches"],
        "aborted": aborted,
        "periods": len(ctx.periods),
        "done_before": counts["done_before"],
        "units_success": counts["success"],
        "not_offered": counts["not_offered"],
        "failed": counts["failed"],
        "failed_units": ctx.failed,
        "funds": counts["funds"],
        "rows": counts["rows"],
        "taiwan_rows": counts["taiwan_rows"],
        "matched": counts["matched"],
        "unmatched": counts["unmatched"],
        "inserted": counts["inserted"],
        "updated": counts["updated"],
        "removed": counts["removed"],
        "unchanged": counts["unchanged"],
        "changed": counts["inserted"] + counts["updated"] + counts["removed"],
        "by_period": ctx.periods,
        "waited_seconds": round(ctx.pacer.waited, 1),
        "duration_seconds": round(time.monotonic() - started, 1),
    }


def _check_range(*values: str | None) -> None:
    """``YYYY-MM`` or a ``ValueError`` (the CLI's JSON ``failed``)."""

    for value in values:
        if value is None:
            continue
        if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", value):
            raise ValueError(f"{value!r} is not a YYYY-MM month")


def backfill(
    db: Session,
    start: str,
    end: str,
    *,
    disclosures: Iterable[str] | None = None,
    fetch: Fetch | None = None,
    now: Callable[[], datetime] = utcnow,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """Ask the site for every period of [START, END] it lists, oldest first."""

    _check_range(start, end)
    if end < start:
        raise ValueError("--to is before --from")
    require_table(db)
    chosen = _disclosures(disclosures)
    started = time.monotonic()
    client = Client() if fetch is None else None
    ctx = _context(db, fetch or client, now, sleep, monotonic, quiet=True)
    aborted = None
    listed: dict[str, list[str]] = {}
    try:
        for disclosure in chosen:
            ctx.forms[disclosure.key] = None
            form = ctx.form(disclosure)
            # When this run saw the dropdown: the periods' first_seen_at.
            seen = _naive(now())
            periods = sorted(p for p in form.periods if start <= p <= end)
            listed[disclosure.key] = [periods[0], periods[-1]] if periods else []
            for period in periods:
                if period_complete(db, disclosure, period):
                    ctx.counts["done_before"] += 1
                    continue
                fetch_period(ctx, disclosure, period, seen)
    except (Aborted, FundHoldingsError) as exc:
        db.rollback()
        aborted = str(exc)
    finally:
        if client is not None:
            client.close()
    return _result(
        ctx, started, aborted, command="backfill", start=start, end=end, listed=listed
    )


def collect(
    db: Session,
    *,
    fetch: Fetch | None = None,
    now: Callable[[], datetime] = utcnow,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
    quiet: bool = True,
    disclosures: Iterable[str] | None = None,
    attempt_seconds: float | None = None,
    step_seconds: float | None = None,
) -> dict[str, Any]:
    """Ask the periods the site lists that this database has not done yet.

    Only from the earliest period this database knows of (the newest the site
    lists when it knows none): history comes by ``backfill`` or ``reread``, never
    by the daily.  A period first listed now gets ``first_seen_at`` now.

    The daily passes ``attempt_seconds`` (each request's whole time) and
    ``step_seconds`` (no request after it; the rest waits for the next run).
    """

    require_table(db)
    started = time.monotonic()
    client = None
    if fetch is None:
        client = Client(
            attempt_seconds,
            None if step_seconds is None else time.monotonic() + step_seconds,
        )
    deadline = None if step_seconds is None else monotonic() + step_seconds
    ctx = _context(
        db, fetch or client, now, sleep, monotonic, quiet=quiet, deadline=deadline
    )
    aborted = None
    new: list[str] = []
    try:
        for disclosure in _disclosures(disclosures):
            form = ctx.form(disclosure)
            seen = _naive(now())
            if not form.periods:
                raise FundHoldingsError(f"{disclosure.page}: the dropdown is empty")
            known = known_periods(db, disclosure)
            floor = known[0] if known else max(form.periods)
            for period in sorted(p for p in form.periods if p >= floor):
                if period_complete(db, disclosure, period):
                    continue
                if period not in known:
                    new.append(f"{disclosure.name}:{period}")
                fetch_period(ctx, disclosure, period, seen)
    except (Aborted, FundHoldingsError) as exc:
        db.rollback()
        aborted = str(exc)
    finally:
        if client is not None:
            client.close()
    filled = refresh_available(db)
    db.commit()
    result = _result(ctx, started, aborted, command="collect", new_periods=new)
    result["available_filled"] = filled
    result["out_of_time"] = aborted is not None and aborted.startswith(OUT_OF_TIME)
    if result["status"] == "success" and not ctx.periods:
        result["status"] = "no_data"
    return result


def _naive(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        return moment
    return moment.astimezone(timezone.utc).replace(tzinfo=None)


# --- reread ------------------------------------------------------------------------


@dataclass(frozen=True)
class Capture:
    relative: Path  # under a raw directory: sitca/<Y>/<m>/<d>/<sha256>.json
    content: bytes
    wrapper: dict[str, Any]
    in_volume: bool


def _captures(root: Path, in_volume: bool) -> Iterator[tuple[Path, Path]]:
    """Each stored answer under ROOT once, by the path ``payload_path`` would name
    (``<sha256>.json``) whether the file is plain or ``.json.gz`` (#1439)."""

    base = root / RAW_SOURCE
    if not base.is_dir():
        return
    found = set()
    for pattern in ("*.json", f"*.json{GZIP_SUFFIX}"):
        for path in base.rglob(pattern):
            if pattern != "*.json":
                path = path.with_name(path.name[: -len(GZIP_SUFFIX)])
            if not path.name.endswith(".meta.json"):
                found.add(path)
    for path in sorted(found):
        yield path, path.relative_to(root)


def read_capture(path: Path, relative: Path, in_volume: bool) -> Capture | None:
    """A stored answer of this module, its name its SHA-256; None for another file."""

    try:
        content = read_raw_file(path)
    except OSError as exc:
        raise FundHoldingsError(f"{path} does not read: {exc}") from exc
    if hashlib.sha256(content).hexdigest() != path.stem:
        raise FundHoldingsError(f"{path} is not its SHA-256")
    try:
        wrapper = json.loads(content.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise FundHoldingsError(f"{path} is not JSON") from exc
    if not isinstance(wrapper, dict) or wrapper.get("format") != RAW_FORMAT:
        return None
    return Capture(relative, content, wrapper, in_volume)


def reread(
    db: Session,
    *,
    fallback_raw_dir: str | None = None,
    start: str | None = None,
    end: str | None = None,
) -> dict[str, Any]:
    """Write every stored answer again; no request.

    The answers are this volume's raw and ``fallback_raw_dir``'s (the other
    volume's raw mounted read-only); one only there is copied here first, with
    its ``.meta.json``, and gets a ``raw_payloads`` row.  The latest answer of a
    unit that checks is written (an answer that does not check is counted, not
    written); the types its dropdown does not offer are ``not_offered``.
    """

    _check_range(start, end)
    require_table(db)
    fallback = Path(fallback_raw_dir) if fallback_raw_dir else None
    if fallback is not None and not fallback.is_dir():
        raise ValueError(f"{fallback} is not a directory")
    started = time.monotonic()
    volume = Path(sources.RAW_DIR)
    counts: Counter[str] = Counter()
    failed: list[dict[str, str]] = []
    best: dict[tuple[str, str, str], tuple[Capture, Form, list[Fund]]] = {}
    seen_relative: set[Path] = set()
    roots = [(volume, True)] + ([(fallback, False)] if fallback else [])
    for root, in_volume in roots:
        for path, relative in _captures(root, in_volume):
            if relative in seen_relative:
                continue
            seen_relative.add(relative)
            counts["files"] += 1
            try:
                capture = read_capture(path, relative, in_volume)
            except FundHoldingsError as exc:
                counts["unreadable"] += 1
                if len(failed) < MAX_LISTED:
                    failed.append({"file": str(relative), "error": str(exc)})
                continue
            if capture is None:
                counts["other_files"] += 1
                continue
            wrapper = capture.wrapper
            if wrapper.get("kind") != "query":
                counts["switches"] += 1
                continue
            period, fund_type = wrapper.get("period"), wrapper.get("fund_type")
            disclosure = BY_NAME.get(wrapper.get("disclosure"))
            if disclosure is None or not period or not fund_type:
                counts["unreadable"] += 1
                continue
            if (start and period < start) or (end and period > end):
                counts["out_of_range"] += 1
                continue
            try:
                form, funds = check_answer(
                    wrapper.get("html", ""), disclosure, period, fund_type
                )
            except FundHoldingsError as exc:
                counts["not_checked"] += 1
                if len(failed) < MAX_LISTED:
                    failed.append({"file": str(relative), "error": str(exc)})
                continue
            key = (disclosure.name, period, fund_type)
            held = best.get(key)
            if held is None or held[0].wrapper["fetched_at"] < wrapper["fetched_at"]:
                best[key] = (capture, form, funds)
    matcher = Matcher(db, t05st02_raw.load_reuse())
    available: dict[str, date | None] = {}
    offered: dict[tuple[str, str], tuple[str, ...]] = {}
    for (name, period, fund_type), (capture, form, funds) in sorted(best.items()):
        disclosure = BY_NAME[name]
        unit = Unit(disclosure, period, fund_type)
        offered[(name, period)] = form.fund_types
        wrapper = capture.wrapper
        fetched = datetime.fromisoformat(wrapper["fetched_at"])
        seen = datetime.fromisoformat(wrapper["first_seen_at"])
        prun = period_run(db, disclosure, period, seen)
        run = _run(db, unit.key, period)
        target = volume / capture.relative
        if not capture.in_volume:
            meta = (fallback / capture.relative).with_suffix(".meta.json")
            sources.ensure_raw_file(target, capture.content, _meta(meta, wrapper))
            counts["copied"] += 1
        sha = capture.relative.stem
        raw = db.scalar(
            select(RawPayload).where(
                RawPayload.source == RAW_SOURCE, RawPayload.sha256 == sha
            )
        )
        if raw is None:
            raw = RawPayload(
                ingestion_run_id=run.id,
                source=RAW_SOURCE,
                endpoint=wrapper["url"],
                payload_path=str(target),
                sha256=sha,
                data_as_of=period,
                collected_at=fetched,
            )
            db.add(raw)
            db.flush()
            counts["raw_rows_added"] += 1
        elif not raw_file_exists(payload_file(raw.payload_path)):
            raw.payload_path = str(target)
        if period not in available:
            available[period] = available_date(db, period)
        written = write_unit(
            db,
            unit,
            funds,
            raw,
            first_seen_at=first_seen(prun),
            matcher=matcher,
            available=available[period],
        )
        run.status = "success"
        run.error = None
        run.records = written["rows"]
        run.finished_at = utcnow()
        run.metadata_json = {
            "raw_payload_id": raw.id,
            "source": SOURCE,
            "reread": True,
            **written,
        }
        db.commit()
        counts["units"] += 1
        for key in (
            "funds",
            "rows",
            "taiwan_rows",
            "matched",
            "unmatched",
            "inserted",
            "updated",
            "removed",
            "unchanged",
        ):
            counts[key] += written[key]
    by_period = []
    for (name, period), types in sorted(offered.items()):
        disclosure = BY_NAME[name]
        prun = _run(db, period_key(disclosure, period), period)
        for fund_type in FUND_TYPES:
            if fund_type in types:
                continue
            run = _run(db, Unit(disclosure, period, fund_type).key, period)
            if run.status != "success":
                run.status = "not_offered"
                run.error = None
                run.records = 0
                run.finished_at = utcnow()
                run.metadata_json = {"offered": list(types), "reread": True}
        _close_period(db, prun, disclosure, period)
        db.commit()
        by_period.append({"disclosure": name, "period": period, "status": prun.status})
    return {
        "status": "partial"
        if counts["unreadable"] or counts["not_checked"]
        else "success",
        "command": "reread",
        "requests": 0,
        "fallback_raw_dir": None if fallback is None else str(fallback),
        "files": counts["files"],
        "other_files": counts["other_files"],
        "switch_captures": counts["switches"],
        "out_of_range": counts["out_of_range"],
        "unreadable": counts["unreadable"],
        "not_checked": counts["not_checked"],
        "problems": failed,
        "copied": counts["copied"],
        "raw_rows_added": counts["raw_rows_added"],
        "units": counts["units"],
        "periods": len(by_period),
        "incomplete_periods": [p for p in by_period if p["status"] != "success"],
        **{
            key: counts[key]
            for key in (
                "funds",
                "rows",
                "taiwan_rows",
                "matched",
                "unmatched",
                "inserted",
                "updated",
                "removed",
                "unchanged",
            )
        },
        "changed": counts["inserted"] + counts["updated"] + counts["removed"],
        "duration_seconds": round(time.monotonic() - started, 1),
    }


def _meta(path: Path, wrapper: dict[str, Any]) -> dict[str, Any]:
    try:
        meta = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(meta, dict):
            return meta
    except (OSError, ValueError):
        pass
    return {
        "source": RAW_SOURCE,
        "endpoint": wrapper["url"],
        "data_as_of": wrapper["period"],
        "collected_at": wrapper["fetched_at"],
    }


# --- entry points ------------------------------------------------------------------


def _with_session(work: Callable[[Session], dict[str, Any]]) -> dict[str, Any]:
    from app.db import SessionLocal

    with SessionLocal() as db:
        try:
            return work(db)
        except ValueError as exc:
            db.rollback()
            return {"status": "failed", "error": str(exc)}


def run_backfill(
    start: str, end: str, disclosures: list[str] | None = None
) -> dict[str, Any]:
    """``worker.cli fund-holdings backfill``."""

    return _with_session(lambda db: backfill(db, start, end, disclosures=disclosures))


def run_collect(*, quiet: bool = True, daily: bool = False) -> dict[str, Any]:
    """``worker.cli fund-holdings collect``; the daily step passes ``daily=True``:
    no quiet hours (it is the daily), ``ATTEMPT_SECONDS`` and ``STEP_SECONDS``."""

    if daily:
        return _with_session(
            lambda db: collect(
                db,
                quiet=False,
                attempt_seconds=ATTEMPT_SECONDS,
                step_seconds=STEP_SECONDS,
            )
        )
    return _with_session(lambda db: collect(db, quiet=quiet))


def run_fund_holdings_step(target: date) -> dict[str, Any]:
    """The daily's ``fund_holdings`` step: one look at the dropdowns, a new period
    asked, within the step's time."""

    return run_collect(daily=True)


def run_reread(
    fallback_raw_dir: str | None = None,
    start: str | None = None,
    end: str | None = None,
) -> dict[str, Any]:
    """``worker.cli fund-holdings reread``."""

    return _with_session(
        lambda db: reread(db, fallback_raw_dir=fallback_raw_dir, start=start, end=end)
    )
