"""投信基金規模、申購買回與基金事件：SITCA IN2201 與 IN2104 (Issue #1422).

Two more tables of the site ``worker.fund_holdings`` reads (#1387 question
7511352443, decision 7511405697; #1 decision 7547569984: the research database
only, the same terms as 基金投資明細).

- **IN2201** 基金資料彙總表－明細（月）by type (``FLOW_TYPE``, AA1): one row a
  share class with its month-end size, NAV, units, holders and the month's
  subscriptions and redemptions (``fund_flows_monthly``).  The ASP.NET form of
  ``worker.fund_holdings``: the first POST with another 年月 than the page's
  answers every type of every company, so a period starts with one POST that
  only switches (its answer is not stored, decision 7511405697 point 3), then
  the query by type, whose answer is stored before it is read.  The answer must
  echo the 年月, the radio ``rbType``, the type and the 標準 columns
  (``check_flow_echo``); its 總計 row and every company's 小計 must be the sum
  of the rows above them, no 統編 twice, every row of the type, and at least
  ``MIN_CLASSES`` classes; else nothing of the period is written.
- **Columns** by the header's names (``COLUMNS``): 13 before 2013-12 (NT$ only),
  17 with the four 原幣 columns, 18 with the 類型 (class note) column (2022-08 on).
  An absent column is NULL; a 0 is kept (an empty class), a blank is NULL.
- **IN2104** 基金成立、更名、合併、消滅: one POST a calendar year, every company
  and every event (``fund_events``), the answer stored before it is read; the
  echo of the dates, company and event must be the query's.  A year asked
  before it ended is asked again by the next ``backfill``.
- **Dates**: ``available_date`` by ``fund_holdings.AVAILABLE_RULE`` (M's data
  after the close of M+1's last session); ``first_seen_at`` the run's look at
  the dropdown (a ``backfill``'s own time).
- **Requests**: ``fund_holdings``' pacing (``REQUEST_INTERVAL_SECONDS`` a host,
  the daily's hours and the even hours waited out, ``ABORT_AFTER_FAILURES``
  failed in a row stop the run).  ``reread`` sends none: it writes the stored
  answers again (``--fallback-raw-dir`` copied in first).

Only on the research database (``worker.cli``'s refusal), holding maintenance
mode; no daily step.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

from sqlalchemy import func, inspect, select
from sqlalchemy.orm import Session

from app.clock import utcnow
from app.models import FundEvent, FundFlowMonthly, IngestionRun, RawPayload
from app.raw_paths import payload_file, raw_file_exists, read_raw_file
from worker import pipeline, sources
from worker.fund_holdings import (
    _OPTION,
    _RADIO,
    _SELECT,
    AVAILABLE_RULE,
    FORM,
    MAX_LISTED,
    Aborted,
    Client,
    Context,
    Fetch,
    FundHoldingsError,
    Pacer,
    _captures,
    _check_range,
    _meta,
    _naive,
    _period,
    available_date,
    form_value,
    month_end,
)
from worker.quarterly_xbrl import research_refusal
from worker.valuation_backfill import TAIPEI

RAW_SOURCE = "sitca"  # raw_payloads.source and the raw directory, as fund_holdings
FLOW_SOURCE = "sitca_in2201"
EVENT_SOURCE = "sitca_in2104"
FLOW_FORMAT = "sitca_in2201_v1"
EVENT_FORMAT = "sitca_in2104_v1"
RUN_TYPE = "fund_flows"
FLOW_KEY = "fund_flows:in2201:{fund_type}:{period}"
EVENT_KEY = "fund_flows:in2104:{year}"
FLOW_URL = "https://www.sitca.org.tw/ROC/Industry/IN2201.aspx?pid=IN2221_01"
EVENT_URL = "https://www.sitca.org.tw/ROC/Industry/IN2104.aspx?pid=IN2213_01"
FLOW_TYPE = "AA1"
# 2021-10 had 175 classes, 2026-10 257 (#1387); the answer to a change of 年月
# lists every type, so a short list is not this query's.
MIN_CLASSES = {"AA1": 100}
STANDARD_COLUMNS = "1"  # ddlQ_COLUMN 標準 (not 定時定額)
FEEDS = ("flows", "events")
# An IN2104 year is complete once asked on or after this day of the next year
# (Taipei): companies register an event some days after its 基準日, so one dated
# late in December may first show in January (review of PR #1424).
EVENTS_FINAL_MONTH_DAY = (2, 1)
# What the page says when a query finds no event (no table then).
NO_EVENTS = "查無"
FIRST_EVENT_YEAR = 2000


class FundFlowsError(FundHoldingsError):
    """An answer that cannot be trusted; nothing of its unit is written."""


# --- text --------------------------------------------------------------------------

_ROW = re.compile(r"<tr([^>]*)>(.*?)</tr>", re.S | re.I)
_CELL = re.compile(r"<t[dh]([^>]*)>(.*?)</t[dh]>", re.S | re.I)
_CLASS = re.compile(r"class\s*=\s*['\"]?([\w-]+)", re.I)
_COLSPAN = re.compile(r"colspan\s*=\s*['\"]?(\d+)", re.I)
_BREAK = re.compile(r"<br\s*/?>", re.I)
_TAG = re.compile(r"<[^>]+>")
_NUMBER = re.compile(r"^-?\d+(?:\.\d+)?$")
_FUND_ID = re.compile(r"^[0-9A-Z]+$")
_TEXT_INPUT = re.compile(r"<input[^>]*>", re.I)


def _plain(cell: str) -> str:
    """A cell's text: tags dropped, every run of spaces one space."""

    text = html.unescape(_TAG.sub(" ", _BREAK.sub(" ", cell)))
    return " ".join(text.replace("　", " ").replace("\xa0", " ").split())


def _joined(cell: str) -> str:
    """A cell's text without any space: a header, an event, a fund's name (as
    ``fund_holdings`` writes names: a note after a ``<br>`` is kept)."""

    text = html.unescape(_TAG.sub("", _BREAK.sub("", cell)))
    return "".join(text.replace("　", " ").replace("\xa0", " ").split())


def base_id(fund_id: str) -> str:
    """The fund's 統編: the class's without its trailing letters."""

    return re.sub(r"[A-Z]+$", "", fund_id)


def parse_number(text: str, what: str) -> float | None:
    value = text.replace(",", "").strip()
    if not value:
        return None
    if not _NUMBER.match(value):
        raise FundFlowsError(f"{what} {text!r} is not a number")
    return float(value)


def _count(text: str, what: str) -> int | None:
    value = parse_number(text, what)
    if value is None:
        return None
    if value != int(value):
        raise FundFlowsError(f"{what} {text!r} is not a whole number")
    return int(value)


# --- the IN2201 form ---------------------------------------------------------------


@dataclass(frozen=True)
class FlowForm:
    hidden: dict[str, str]
    periods: tuple[str, ...]
    period: str | None
    radio: str | None
    fund_type: str | None
    fund_types: tuple[str, ...]
    columns: str | None


_HIDDEN = re.compile(
    r'<input type="hidden" name="([^"]+)" id="[^"]*" value="([^"]*)"', re.I
)


def _selects(page: str) -> dict[str, tuple[list[str], str | None]]:
    selects: dict[str, tuple[list[str], str | None]] = {}
    for name, body in _SELECT.findall(page):
        values, chosen = [], None
        for attributes, value in _OPTION.findall(body):
            values.append(html.unescape(value))
            if "selected" in attributes:
                chosen = html.unescape(value)
        selects[name.removeprefix(FORM)] = (values, chosen)
    return selects


def parse_flow_form(page: str) -> FlowForm:
    """IN2201's hidden fields, dropdowns and radio; raise when it has no form."""

    hidden = {name: html.unescape(value) for name, value in _HIDDEN.findall(page)}
    selects = _selects(page)
    radio = None
    for tag in _RADIO.findall(page):
        if f'name="{FORM}rdo1"' in tag and "checked" in tag:
            match = re.search(r'value="([^"]*)"', tag)
            radio = match.group(1) if match else None
    if "__VIEWSTATE" not in hidden or "ddlQ_YM" not in selects:
        raise FundFlowsError("the IN2201 page has no query form")
    periods, chosen = selects["ddlQ_YM"]
    types, fund_type = selects.get("ddlQ_CLASS", ([], None))
    return FlowForm(
        hidden=hidden,
        periods=tuple(_period(value) for value in periods),
        period=_period(chosen) if chosen else None,
        radio=radio,
        fund_type=fund_type,
        fund_types=tuple(value for value in types if value != "0"),
        columns=selects.get("ddlQ_COLUMN", ([], None))[1],
    )


def flow_fields(form: FlowForm, period: str, fund_type: str) -> dict[str, str]:
    return {
        **form.hidden,
        f"{FORM}ddlQ_YM": form_value(period),
        f"{FORM}ddlQ_COLUMN": STANDARD_COLUMNS,
        f"{FORM}rdo1": "rbType",
        f"{FORM}ddlQ_CLASS": fund_type,
        f"{FORM}BtnQuery": "查詢",
    }


def check_flow_echo(form: FlowForm, period: str, fund_type: str) -> None:
    echoed = (form.period, form.radio, form.fund_type, form.columns)
    if echoed != (period, "rbType", fund_type, STANDARD_COLUMNS):
        raise FundFlowsError(
            f"the answer is not {period} {fund_type} by type: 年月 {form.period!r}, "
            f"radio {form.radio!r}, type {form.fund_type!r}, columns {form.columns!r}"
        )


# --- the IN2201 table --------------------------------------------------------------

# The header's names (spaces and breaks dropped) to the row's fields; None: kept
# only in the raw (市場占有率).
COLUMNS: dict[str, str | None] = {
    "類型代號": "fund_type",
    "基金統編": "fund_id",
    "基金名稱": "fund_name",
    "類型": "share_class_note",
    "計價幣別": "currency",
    "基金規模(台幣)": "aum_twd",
    "基金規模(原幣)": "aum_orig",
    "基金規模市場占有率": None,
    "單位淨值(台幣)": "nav_twd",
    "單位淨值(原幣)": "nav_orig",
    "受益權單位數": "units",
    "自然人受益人數": "holders_natural",
    "法人受益人數": "holders_legal",
    "總受益人數": "holders_total",
    "本月申購總金額(台幣)": "subscription_twd",
    "本月申購總金額(原幣)": "subscription_orig",
    "本月買回總金額(台幣)": "redemption_twd",
    "本月買回總金額(原幣)": "redemption_orig",
}
ORIGINAL = {
    "基金規模(原幣)",
    "單位淨值(原幣)",
    "本月申購總金額(原幣)",
    "本月買回總金額(原幣)",
}
NT_ONLY = frozenset(set(COLUMNS) - ORIGINAL - {"類型"})  # 13: to 2013-11
WITH_ORIGINAL = NT_ONLY | ORIGINAL  # 17
WITH_NOTE = WITH_ORIGINAL | {"類型"}  # 18: 2022-08 on
LAYOUTS = (NT_ONLY, WITH_ORIGINAL, WITH_NOTE)
NUMBERS = (
    "aum_twd",
    "aum_orig",
    "nav_twd",
    "nav_orig",
    "units",
    "subscription_twd",
    "subscription_orig",
    "redemption_twd",
    "redemption_orig",
)
COUNTS = ("holders_natural", "holders_legal", "holders_total")
# The 總計 and 小計 rows' columns that must be the rows' sum: NT$ amounts and
# holders to the unit, units to 0.01 a row (each row's is rounded to 0.01).
SUMMED = ("aum_twd", "subscription_twd", "redemption_twd", *COUNTS)
UNITS_TOLERANCE = 0.01
DATA_ROWS = {"DTodd", "DTeven"}
SUBTOTAL, TOTAL = "DTsubtotal", "DTtotal"


@dataclass(frozen=True)
class ShareClass:
    fund_type: str
    fund_id: str
    fund_name: str
    share_class_note: str | None
    currency: str
    values: dict[str, float | int | None]

    @property
    def fund_base_id(self) -> str:
        return base_id(self.fund_id)


@dataclass(frozen=True)
class FlowTable:
    columns: int
    classes: list[ShareClass]
    total: dict[str, float | int | None]


def _header_names(cells: list[tuple[str, str]]) -> list[str]:
    return [_joined(cell) for _, cell in cells]


def _row_values(
    texts: list[str], names: list[str], what: str
) -> dict[str, float | int | None]:
    values: dict[str, float | int | None] = {}
    for name, text in zip(names, texts):
        key = COLUMNS[name]
        if key in NUMBERS:
            values[key] = parse_number(text, f"{what} {name}")
        elif key in COUNTS:
            values[key] = _count(text, f"{what} {name}")
    return values


def _check_sum(
    label: str,
    rows: list[ShareClass],
    stated: dict[str, float | int | None],
) -> None:
    if not rows:
        raise FundFlowsError(f"{label} has no rows above it")
    for key in (*SUMMED, "units"):
        if key not in stated:
            continue
        given = stated[key]
        listed = sum(row.values.get(key) or 0 for row in rows)
        if given is None:
            if listed:
                raise FundFlowsError(
                    f"{label} {key} is blank, the rows add to {listed}"
                )
            continue
        allowed = UNITS_TOLERANCE * (len(rows) + 1) if key == "units" else 0.5
        if abs(listed - given) > allowed:
            raise FundFlowsError(f"{label} {key} {given}, the rows add to {listed}")


def parse_flow_table(page: str, fund_type: str) -> FlowTable:
    """The classes of an IN2201 answer; raise when the table does not read or add up."""

    start = page.find("DTHeader")
    if start < 0:
        raise FundFlowsError("the answer has no IN2201 table")
    begin = page.rfind("<table", 0, start)
    end = page.find("</table>", start)
    if begin < 0 or end < 0:
        raise FundFlowsError("the IN2201 table does not end")
    rows = _ROW.findall(page[begin:end])
    names = _header_names(_CELL.findall(rows[0][1]))
    if len(set(names)) != len(names) or frozenset(names) not in LAYOUTS:
        raise FundFlowsError(f"the columns changed: {names!r}")
    position = {name: index for index, name in enumerate(names)}
    classes: list[ShareClass] = []
    group: list[ShareClass] = []
    total: dict[str, float | int | None] | None = None
    for attributes, body in rows[1:]:
        cells = _CELL.findall(body)
        kinds = {
            match.group(1)
            for match in (_CLASS.search(a + " " + attributes) for a, _ in cells)
            if match
        }
        kind = next(iter(kinds)) if len(kinds) == 1 else None
        if total is not None:
            raise FundFlowsError("a row after the 總計 row")
        if kind in DATA_ROWS:
            if len(cells) != len(names):
                raise FundFlowsError(f"a row of {len(cells)} cells, not {len(names)}")
            texts = [_plain(cell) for _, cell in cells]
            fund_id = texts[position["基金統編"]]
            what = f"{fund_id or 'a row'}"
            if not _FUND_ID.match(fund_id) or not base_id(fund_id):
                raise FundFlowsError(f"統編 {fund_id!r}")
            row_type = texts[position["類型代號"]]
            if row_type != fund_type:
                raise FundFlowsError(f"{what}: type {row_type!r}, not {fund_type}")
            name = _joined(cells[position["基金名稱"]][1])
            currency = texts[position["計價幣別"]]
            if not name or not currency:
                raise FundFlowsError(f"{what}: no name or currency")
            note = None
            if "類型" in position:
                note = _joined(cells[position["類型"]][1]) or None
            share = ShareClass(
                fund_type=row_type,
                fund_id=fund_id,
                fund_name=name,
                share_class_note=note,
                currency=currency,
                values=_row_values(texts, names, what),
            )
            classes.append(share)
            group.append(share)
            continue
        if kind not in (SUBTOTAL, TOTAL):
            raise FundFlowsError(f"a row of class {sorted(kinds)!r}")
        span = _COLSPAN.search(cells[0][0]) if cells else None
        width = int(span.group(1)) if span else 1
        if len(cells) - 1 + width != len(names):
            raise FundFlowsError(f"a {kind} row of {len(cells)} cells")
        texts = [_plain(cell) for _, cell in cells]
        label = texts[0] or kind
        stated = _row_values(texts[1:], names[width:], label)
        if kind == SUBTOTAL:
            _check_sum(f"小計 {label}", group, stated)
            group = []
            continue
        if label != "總計":
            raise FundFlowsError(f"the total row is {label!r}")
        if group:
            raise FundFlowsError("rows after the last 小計 and before 總計")
        _check_sum("總計", classes, stated)
        total = stated
    if total is None:
        raise FundFlowsError("the IN2201 table has no 總計 row")
    ids = Counter(item.fund_id for item in classes)
    twice = sorted(key for key, count in ids.items() if count > 1)
    if twice:
        raise FundFlowsError(f"統編 listed twice: {twice[:3]}")
    return FlowTable(columns=len(names), classes=classes, total=total)


def check_flow_answer(
    page: str, period: str, fund_type: str
) -> tuple[FlowForm, FlowTable]:
    """The form and table of a query's answer; raise unless it is the query's."""

    form = parse_flow_form(page)
    check_flow_echo(form, period, fund_type)
    table = parse_flow_table(page, fund_type)
    least = MIN_CLASSES.get(fund_type, 0)
    if len(table.classes) < least:
        raise FundFlowsError(
            f"{period} {fund_type}: {len(table.classes)} classes, fewer than {least}"
        )
    return form, table


# --- the IN2104 form and table -----------------------------------------------------

EVENT_HEADER = ["基金統編", "公司名稱", "基金目前名稱", "基準日", "事件", "說明"]
KNOWN_EVENTS = (
    "基金成立",
    "基金更名",
    "基金改型",
    "基金合併",
    "基金被併",
    "基金分割",
    "基金被分",
    "基金追加發行",
    "基金移轉",
    "基金清算",
    "基金級別消滅",
)


@dataclass(frozen=True)
class Event:
    fund_id: str
    company_name: str
    fund_name: str
    event_date: date
    event: str
    description: str

    @property
    def entry_key(self) -> str:
        content = "\x1f".join(
            (self.fund_id, self.event_date.isoformat(), self.event, self.description)
        )
        return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _inputs(page: str) -> dict[str, str]:
    values = {}
    for tag in _TEXT_INPUT.findall(page):
        name = re.search(r'name="([^"]+)"', tag)
        if name and 'type="text"' in tag:
            value = re.search(r'value="([^"]*)"', tag)
            values[name.group(1).removeprefix(FORM)] = html.unescape(
                value.group(1) if value else ""
            )
    return values


def event_hidden(page: str) -> dict[str, str]:
    hidden = {name: html.unescape(value) for name, value in _HIDDEN.findall(page)}
    if "__VIEWSTATE" not in hidden or "ddlQ_Type" not in _selects(page):
        raise FundFlowsError("the IN2104 page has no query form")
    return hidden


def event_fields(hidden: dict[str, str], first: date, last: date) -> dict[str, str]:
    return {
        **hidden,
        f"{FORM}ddlQ_Comid": "",
        f"{FORM}ddlQ_FundNo": "",
        f"{FORM}txtQ_SDate": first.strftime("%Y%m%d"),
        f"{FORM}txtQ_EDate": last.strftime("%Y%m%d"),
        f"{FORM}ddlQ_Type": "",
        f"{FORM}txtQ_Keyword": "",
        f"{FORM}BtnQuery": "查詢",
    }


def check_event_echo(page: str, first: date, last: date) -> None:
    inputs, selects = _inputs(page), _selects(page)
    echoed = (
        inputs.get("txtQ_SDate"),
        inputs.get("txtQ_EDate"),
        selects.get("ddlQ_Comid", ([], None))[1] or "",
        selects.get("ddlQ_Type", ([], None))[1] or "",
        inputs.get("txtQ_Keyword", ""),
    )
    asked = (first.strftime("%Y%m%d"), last.strftime("%Y%m%d"), "", "", "")
    if echoed != asked:
        raise FundFlowsError(f"the IN2104 answer is not {asked}: {echoed}")


def parse_events(page: str, first: date, last: date) -> list[Event]:
    """The events of an IN2104 answer, as listed; raise when the table does not read."""

    check_event_echo(page, first, last)
    start = page.find(">基金統編<")
    if start < 0:
        if NO_EVENTS in _plain(page):
            return []  # the query found no event (the form echoed above)
        raise FundFlowsError("the answer has no IN2104 table")
    begin = page.rfind("<table", 0, start)
    end = page.find("</table>", start)
    rows = _ROW.findall(page[begin:end])
    header = _header_names(_CELL.findall(rows[0][1]))
    if header != EVENT_HEADER:
        raise FundFlowsError(f"the IN2104 columns changed: {header!r}")
    events = []
    for _, body in rows[1:]:
        cells = _CELL.findall(body)
        if len(cells) != len(EVENT_HEADER):
            raise FundFlowsError(f"an IN2104 row of {len(cells)} cells")
        texts = [_plain(cell) for _, cell in cells]
        fund_id, company, name, day, _, description = texts
        if not _FUND_ID.match(fund_id) or not base_id(fund_id):
            raise FundFlowsError(f"IN2104 統編 {fund_id!r}")
        try:
            event_date = datetime.strptime(day, "%Y%m%d").date()
        except ValueError as exc:
            raise FundFlowsError(f"{fund_id}: 基準日 {day!r}") from exc
        if not first <= event_date <= last:
            raise FundFlowsError(f"{fund_id}: 基準日 {day} outside {first}～{last}")
        event = _joined(cells[4][1])
        if not event:
            raise FundFlowsError(f"{fund_id}: no 事件")
        events.append(Event(fund_id, company, name, event_date, event, description))
    return events


# --- the manifest ------------------------------------------------------------------


def _run(db: Session, key: str, run_date: date, data_as_of: str) -> IngestionRun:
    run = db.scalar(select(IngestionRun).where(IngestionRun.request_key == key))
    if run is None:
        run = IngestionRun(
            run_type=RUN_TYPE,
            source=FLOW_SOURCE if ":in2201:" in key else EVENT_SOURCE,
            run_date=run_date,
            status="running",
            request_key=key,
            data_as_of=data_as_of,
            metadata_json={},
        )
        db.add(run)
        db.flush()
    return run


def flow_run(db: Session, period: str, fund_type: str = FLOW_TYPE) -> IngestionRun:
    key = FLOW_KEY.format(fund_type=fund_type, period=period)
    return _run(db, key, month_end(period), period)


def event_run(db: Session, year: int) -> IngestionRun:
    return _run(db, EVENT_KEY.format(year=year), date(year, 12, 31), str(year))


def _first_seen(run: IngestionRun, seen: datetime) -> datetime:
    """The period's ``first_seen_at``: the earliest of the runs' looks."""

    metadata = dict(run.metadata_json or {})
    stored = metadata.get("first_seen_at")
    if stored is not None and datetime.fromisoformat(stored) <= seen:
        return datetime.fromisoformat(stored)
    metadata["first_seen_at"] = seen.isoformat()
    run.metadata_json = metadata
    return seen


def _finish(
    run: IngestionRun, status: str, records: int, metadata: dict[str, Any]
) -> None:
    first = (run.metadata_json or {}).get("first_seen_at")
    run.status = status
    run.error = metadata.get("error")
    run.records = records
    run.finished_at = utcnow()
    run.metadata_json = {
        **({"first_seen_at": first} if first else {}),
        **metadata,
    }


# --- the raw -----------------------------------------------------------------------


def wrap_answer(
    *,
    fmt: str,
    url: str,
    fields: dict[str, str],
    unit: dict[str, Any],
    fetched_at: datetime,
    status: int,
    page: str,
) -> dict[str, Any]:
    """The raw of a POST: the page as answered and what was asked (no hidden fields)."""

    return {
        "format": fmt,
        "url": url,
        "form": {k: v for k, v in fields.items() if not k.startswith("__")},
        **unit,
        "fetched_at": fetched_at.isoformat(),
        "status": status,
        "html": page,
    }


def _store(
    db: Session, run: IngestionRun, wrapper: dict[str, Any], data_as_of: str
) -> RawPayload:
    fetched = datetime.fromisoformat(wrapper["fetched_at"])
    captured = sources.capture_payload(
        RAW_SOURCE, wrapper["url"], wrapper, data_as_of, collected_at=fetched
    )
    return pipeline._upsert_raw_payload(db, run, captured)


# --- writing -----------------------------------------------------------------------

FLOW_FIELDS = (
    "fund_type",
    "fund_base_id",
    "fund_name",
    "share_class_note",
    "currency",
    *NUMBERS,
    *COUNTS,
    "available_date",
    "available_rule",
    "first_seen_at",
    "collected_at",
    "raw_payload_id",
    "source",
)


def write_flows(
    db: Session,
    period: str,
    table: FlowTable,
    raw: RawPayload,
    *,
    first_seen_at: datetime,
    available: date | None,
) -> dict[str, Any]:
    """Make the period's rows the answer's: insert, update, remove; a row's
    ``first_seen_at`` never moves later."""

    held = {
        row.fund_id: row
        for row in db.scalars(
            select(FundFlowMonthly).where(FundFlowMonthly.period == period)
        )
    }
    counts: Counter[str] = Counter()
    for item in table.classes:
        row = held.pop(item.fund_id, None)
        first = first_seen_at
        if row is not None and row.first_seen_at is not None:
            first = min(first, row.first_seen_at)
        fields: dict[str, Any] = {
            "fund_type": item.fund_type,
            "fund_base_id": item.fund_base_id,
            "fund_name": item.fund_name,
            "share_class_note": item.share_class_note,
            "currency": item.currency,
            **{key: item.values.get(key) for key in (*NUMBERS, *COUNTS)},
            "available_date": available,
            "available_rule": AVAILABLE_RULE,
            "first_seen_at": first,
            "collected_at": raw.collected_at,
            "raw_payload_id": raw.id,
            "source": FLOW_SOURCE,
        }
        if row is None:
            db.add(FundFlowMonthly(period=period, fund_id=item.fund_id, **fields))
            counts["inserted"] += 1
        elif any(getattr(row, name) != value for name, value in fields.items()):
            for name, value in fields.items():
                setattr(row, name, value)
            counts["updated"] += 1
        else:
            counts["unchanged"] += 1
    for row in held.values():
        db.delete(row)
        counts["removed"] += 1
    return {
        "columns": table.columns,
        "classes": len(table.classes),
        "funds": len({item.fund_base_id for item in table.classes}),
        "aum_twd_rows": sum(item.values.get("aum_twd") or 0 for item in table.classes),
        "aum_twd_total_row": table.total.get("aum_twd"),
        "empty_classes": sum(
            1 for item in table.classes if item.values.get("aum_twd") == 0
        ),
        **{k: counts[k] for k in ("inserted", "updated", "removed", "unchanged")},
    }


def write_events(
    db: Session, year: int, events: list[Event], raw: RawPayload
) -> dict[str, Any]:
    """Make the year's rows the answer's (one row an event): insert, update, remove."""

    first, last = date(year, 1, 1), date(year, 12, 31)
    held = {
        row.entry_key: row
        for row in db.scalars(
            select(FundEvent).where(
                FundEvent.source == EVENT_SOURCE,
                FundEvent.event_date >= first,
                FundEvent.event_date <= last,
            )
        )
    }
    counts: Counter[str] = Counter()
    kinds: Counter[str] = Counter()
    unique: dict[str, Event] = {}
    for item in events:
        if item.entry_key in unique:
            counts["duplicates"] += 1
            continue
        unique[item.entry_key] = item
        kinds[item.event] += 1
    for key, item in unique.items():
        row = held.pop(key, None)
        fields = {
            "fund_id": item.fund_id,
            "fund_base_id": base_id(item.fund_id),
            "company_name": item.company_name,
            "fund_name": item.fund_name,
            "event_date": item.event_date,
            "event": item.event,
            "description": item.description,
            "collected_at": raw.collected_at,
            "raw_payload_id": raw.id,
        }
        if row is None:
            db.add(FundEvent(entry_key=key, source=EVENT_SOURCE, **fields))
            counts["inserted"] += 1
        elif any(getattr(row, name) != value for name, value in fields.items()):
            for name, value in fields.items():
                setattr(row, name, value)
            counts["updated"] += 1
        else:
            counts["unchanged"] += 1
    for row in held.values():
        db.delete(row)
        counts["removed"] += 1
    unknown = sorted(kind for kind in kinds if kind not in KNOWN_EVENTS)
    return {
        "events": len(unique),
        "duplicates": counts["duplicates"],
        "by_event": dict(sorted(kinds.items())),
        "unknown_events": unknown,
        **{k: counts[k] for k in ("inserted", "updated", "removed", "unchanged")},
    }


def refresh_available(db: Session) -> int:
    """Fill ``available_date`` where it was NULL and can now be told."""

    filled = 0
    periods = db.scalars(
        select(FundFlowMonthly.period)
        .where(FundFlowMonthly.available_date.is_(None))
        .distinct()
    ).all()
    for period in periods:
        day = available_date(db, period)
        if day is None:
            continue
        for row in db.scalars(
            select(FundFlowMonthly).where(
                FundFlowMonthly.period == period,
                FundFlowMonthly.available_date.is_(None),
            )
        ):
            row.available_date = day
            filled += 1
    return filled


# --- backfill ----------------------------------------------------------------------


@dataclass
class State:
    ctx: Context
    flow_form: FlowForm | None = None
    by_period: list[dict[str, Any]] = field(default_factory=list)
    by_year: list[dict[str, Any]] = field(default_factory=list)


def _post(
    state: State,
    url: str,
    fields: dict[str, str],
    run: IngestionRun,
    fmt: str,
    unit: dict[str, Any],
    data_as_of: str,
) -> tuple[str, RawPayload]:
    ctx = state.ctx
    fetched = _naive(ctx.now())
    page = ctx.request("POST", url, fields)
    wrapper = wrap_answer(
        fmt=fmt,
        url=url,
        fields=fields,
        unit=unit,
        fetched_at=fetched,
        status=200,
        page=page,
    )
    raw = _store(ctx.db, run, wrapper, data_as_of)
    ctx.db.commit()
    return page, raw


def _flow_page(state: State) -> FlowForm:
    if state.flow_form is None:
        state.flow_form = parse_flow_form(state.ctx.request("GET", FLOW_URL))
    return state.flow_form


def fetch_flow_period(
    state: State, period: str, seen: datetime, fund_type: str = FLOW_TYPE
) -> dict[str, Any]:
    """Ask one period's FUND_TYPE; written or failed whole."""

    ctx, db = state.ctx, state.ctx.db
    run = flow_run(db, period, fund_type)
    seen = _first_seen(run, seen)
    db.commit()
    summary: dict[str, Any] = {"period": period, "fund_type": fund_type}
    raw = None
    try:
        form = _flow_page(state)
        if not form.fund_types:
            raise FundFlowsError("the IN2201 page offers no type")
        if form.period != period:
            # The switch: its answer lists every type and is not stored.
            ctx.counts["switches"] += 1
            asked = fund_type if fund_type in form.fund_types else form.fund_types[0]
            page = ctx.request("POST", FLOW_URL, flow_fields(form, period, asked))
            form = state.flow_form = parse_flow_form(page)
            if form.period != period:
                raise FundFlowsError(
                    f"the page stayed on 年月 {form.period!r} after a switch to {period}"
                )
        if fund_type not in form.fund_types:
            _finish(run, "not_offered", 0, {"offered": list(form.fund_types)})
            db.commit()
            ctx.counts["not_offered"] += 1
            summary["status"] = "not_offered"
            state.by_period.append(summary)
            return summary
        fields = flow_fields(form, period, fund_type)
        page, raw = _post(
            state,
            FLOW_URL,
            fields,
            run,
            FLOW_FORMAT,
            {
                "period": period,
                "fund_type": fund_type,
                "first_seen_at": seen.isoformat(),
            },
            period,
        )
        try:
            state.flow_form = parse_flow_form(page)
        except FundFlowsError:
            state.flow_form = None
        _, table = check_flow_answer(page, period, fund_type)
        written = write_flows(
            db,
            period,
            table,
            raw,
            first_seen_at=seen,
            available=available_date(db, period),
        )
    except FundHoldingsError as exc:
        db.rollback()
        run = flow_run(db, period, fund_type)
        _finish(
            run,
            "failed",
            0,
            {
                "error": str(exc),
                "raw_payload_id": raw.id if raw is not None else None,
            },
        )
        db.commit()
        ctx.fail_flow(period, str(exc))
        summary.update(status="failed", error=str(exc))
        state.by_period.append(summary)
        return summary
    _finish(
        run,
        "success",
        written["classes"],
        {"raw_payload_id": raw.id, "raw_sha256": raw.sha256, **written},
    )
    db.commit()
    ctx.counts["periods_success"] += 1
    ctx.counts["rows"] += written["classes"]
    for key in ("inserted", "updated", "removed", "unchanged"):
        ctx.counts[key] += written[key]
    summary.update(status="success", raw_sha256=raw.sha256, **written)
    state.by_period.append(summary)
    return summary


def _event_done(run: IngestionRun | None, year: int) -> bool:
    """Asked on or after ``EVENTS_FINAL_MONTH_DAY`` of the next year: no later
    event of it to come."""

    if run is None or run.status != "success":
        return False
    asked = (run.metadata_json or {}).get("fetched_at")
    if not asked:
        return False
    moment = datetime.fromisoformat(asked)
    if moment.tzinfo is None:  # the raw's times are UTC
        moment = moment.replace(tzinfo=timezone.utc)
    final = date(year + 1, *EVENTS_FINAL_MONTH_DAY)
    return moment.astimezone(TAIPEI).date() >= final


def fetch_event_year(state: State, year: int, hidden: dict[str, str]) -> dict[str, Any]:
    ctx, db = state.ctx, state.ctx.db
    first, last = date(year, 1, 1), date(year, 12, 31)
    run = event_run(db, year)
    db.commit()
    summary: dict[str, Any] = {"year": year}
    raw = None
    try:
        fields = event_fields(hidden, first, last)
        page, raw = _post(
            state,
            EVENT_URL,
            fields,
            run,
            EVENT_FORMAT,
            {"year": year, "first": first.isoformat(), "last": last.isoformat()},
            str(year),
        )
        events = parse_events(page, first, last)
        written = write_events(db, year, events, raw)
    except FundHoldingsError as exc:
        db.rollback()
        run = event_run(db, year)
        _finish(
            run,
            "failed",
            0,
            {
                "error": str(exc),
                "raw_payload_id": raw.id if raw is not None else None,
            },
        )
        db.commit()
        ctx.fail_year(year, str(exc))
        summary.update(status="failed", error=str(exc))
        state.by_year.append(summary)
        return summary
    _finish(
        run,
        "success",
        written["events"],
        {
            "raw_payload_id": raw.id,
            "raw_sha256": raw.sha256,
            "fetched_at": raw.collected_at.isoformat(),
            **written,
        },
    )
    db.commit()
    ctx.counts["years_success"] += 1
    ctx.counts["events"] += written["events"]
    for key in ("inserted", "updated", "removed", "unchanged"):
        ctx.counts[key] += written[key]
    summary.update(status="success", raw_sha256=raw.sha256, **written)
    state.by_year.append(summary)
    return summary


class FlowContext(Context):
    """``fund_holdings.Context`` (pacing, failures in a row, the request count)
    with this module's failure lists."""

    def fail_flow(self, period: str, error: str) -> None:
        self.counts["failed"] += 1
        if len(self.failed) < MAX_LISTED:
            self.failed.append({"feed": "flows", "period": period, "error": error})

    def fail_year(self, year: int, error: str) -> None:
        self.counts["failed"] += 1
        if len(self.failed) < MAX_LISTED:
            self.failed.append({"feed": "events", "year": str(year), "error": error})


def require_tables(db: Session) -> None:
    inspector = inspect(db.get_bind())
    for model in (FundFlowMonthly, FundEvent):
        if not inspector.has_table(model.__tablename__):
            raise ValueError(f"{model.__tablename__} is missing: run init-db first")


def _feeds(names: Iterable[str] | None) -> list[str]:
    chosen = list(names or FEEDS)
    unknown = [name for name in chosen if name not in FEEDS]
    if unknown:
        raise ValueError(f"unknown feed {unknown[0]!r}")
    return [name for name in FEEDS if name in chosen]


def backfill(
    db: Session,
    start: str,
    end: str,
    *,
    feeds: Iterable[str] | None = None,
    fetch: Fetch | None = None,
    now: Callable[[], datetime] = utcnow,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """Ask the site for [START, END] (``YYYY-MM``): IN2201 the periods its
    dropdown lists, IN2104 the calendar years of the range; done ones are not
    asked again (a year asked before its end is)."""

    _check_range(start, end)
    if end < start:
        raise ValueError("--to is before --from")
    first_year = int(start[:4])
    if first_year < FIRST_EVENT_YEAR:
        raise ValueError(f"--from before {FIRST_EVENT_YEAR}")
    require_tables(db)
    chosen = _feeds(feeds)
    started = time.monotonic()
    client = Client() if fetch is None else None
    ctx = FlowContext(
        db=db,
        fetch=fetch or client,
        pacer=Pacer(now, sleep, monotonic, quiet=True),
        now=now,
    )
    state = State(ctx)
    aborted = None
    listed: list[str] = []
    try:
        if "flows" in chosen:
            form = _flow_page(state)
            seen = _naive(now())
            periods = sorted(p for p in form.periods if start <= p <= end)
            listed = [periods[0], periods[-1]] if periods else []
            for period in periods:
                run = db.scalar(
                    select(IngestionRun).where(
                        IngestionRun.request_key
                        == FLOW_KEY.format(fund_type=FLOW_TYPE, period=period)
                    )
                )
                if run is not None and run.status in ("success", "not_offered"):
                    ctx.counts["done_before"] += 1
                    continue
                fetch_flow_period(state, period, seen)
        if "events" in chosen:
            hidden = None
            for year in range(first_year, int(end[:4]) + 1):
                run = db.scalar(
                    select(IngestionRun).where(
                        IngestionRun.request_key == EVENT_KEY.format(year=year)
                    )
                )
                if _event_done(run, year):
                    ctx.counts["years_done_before"] += 1
                    continue
                if hidden is None:
                    hidden = event_hidden(ctx.request("GET", EVENT_URL))
                fetch_event_year(state, year, hidden)
    except (Aborted, FundHoldingsError) as exc:
        db.rollback()
        aborted = str(exc)
    finally:
        if client is not None:
            client.close()
    filled = refresh_available(db)
    db.commit()
    counts = ctx.counts
    return {
        "status": "partial" if counts["failed"] or aborted else "success",
        "command": "backfill",
        "start": start,
        "end": end,
        "feeds": chosen,
        "listed": listed,
        "requests": counts["requests"],
        "switches": counts["switches"],
        "aborted": aborted,
        "periods": len(state.by_period),
        "periods_success": counts["periods_success"],
        "done_before": counts["done_before"],
        "not_offered": counts["not_offered"],
        "years": len(state.by_year),
        "years_success": counts["years_success"],
        "years_done_before": counts["years_done_before"],
        "failed": counts["failed"],
        "failed_units": ctx.failed,
        "rows": counts["rows"],
        "events": counts["events"],
        **{k: counts[k] for k in ("inserted", "updated", "removed", "unchanged")},
        "changed": counts["inserted"] + counts["updated"] + counts["removed"],
        "available_filled": filled,
        "by_period": state.by_period,
        "by_year": state.by_year,
        "waited_seconds": round(ctx.pacer.waited, 1),
        "duration_seconds": round(time.monotonic() - started, 1),
    }


# --- reread ------------------------------------------------------------------------


def _read(path: Path) -> tuple[dict[str, Any] | None, bytes]:
    """A stored answer of this module (its name its SHA-256), None for another
    file's; and the file's bytes."""

    try:
        content = read_raw_file(path)
    except OSError as exc:
        raise FundFlowsError(f"{path} does not read: {exc}") from exc
    if hashlib.sha256(content).hexdigest() != path.stem:
        raise FundFlowsError(f"{path} is not its SHA-256")
    try:
        wrapper = json.loads(content.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise FundFlowsError(f"{path} is not JSON") from exc
    if not isinstance(wrapper, dict) or wrapper.get("format") not in (
        FLOW_FORMAT,
        EVENT_FORMAT,
    ):
        return None, content
    return wrapper, content


def _raw_row(
    db: Session,
    run: IngestionRun,
    relative: Path,
    target: Path,
    wrapper: dict[str, Any],
    data_as_of: str,
    counts: Counter[str],
) -> RawPayload:
    sha = relative.stem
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
            data_as_of=data_as_of,
            collected_at=datetime.fromisoformat(wrapper["fetched_at"]),
        )
        db.add(raw)
        db.flush()
        counts["raw_rows_added"] += 1
    elif not raw_file_exists(payload_file(raw.payload_path)):
        raw.payload_path = str(target)
    return raw


def reread(
    db: Session,
    *,
    fallback_raw_dir: str | None = None,
    start: str | None = None,
    end: str | None = None,
) -> dict[str, Any]:
    """Write every stored answer again; no request.

    The answers are this volume's raw and ``fallback_raw_dir``'s; one only there
    is copied here first, with its ``.meta.json``, and gets a ``raw_payloads``
    row.  The latest answer of a period (IN2201) or year (IN2104) that checks is
    written; one that does not check is counted, not written.  START and END
    (``YYYY-MM``) bound the periods, and the years by their first four digits.
    """

    _check_range(start, end)
    require_tables(db)
    fallback = Path(fallback_raw_dir) if fallback_raw_dir else None
    if fallback is not None and not fallback.is_dir():
        raise ValueError(f"{fallback} is not a directory")
    started = time.monotonic()
    volume = Path(sources.RAW_DIR)
    counts: Counter[str] = Counter()
    problems: list[dict[str, str]] = []
    flows: dict[str, tuple[Path, bool, bytes, dict[str, Any], FlowTable]] = {}
    years: dict[int, tuple[Path, bool, bytes, dict[str, Any], list[Event]]] = {}
    seen_relative: set[Path] = set()

    def problem(relative: Path, error: str) -> None:
        if len(problems) < MAX_LISTED:
            problems.append({"file": str(relative), "error": error})

    roots = [(volume, True)] + ([(fallback, False)] if fallback else [])
    for root, in_volume in roots:
        for path, relative in _captures(root, in_volume):
            if relative in seen_relative:
                continue
            seen_relative.add(relative)
            counts["files"] += 1
            try:
                wrapper, content = _read(path)
            except FundFlowsError as exc:
                counts["unreadable"] += 1
                problem(relative, str(exc))
                continue
            if wrapper is None:
                counts["other_files"] += 1
                continue
            try:
                if wrapper["format"] == FLOW_FORMAT:
                    period, fund_type = wrapper.get("period"), wrapper.get("fund_type")
                    if not period or fund_type != FLOW_TYPE:
                        raise FundFlowsError("not an IN2201 AA1 answer")
                    if (start and period < start) or (end and period > end):
                        counts["out_of_range"] += 1
                        continue
                    _, table = check_flow_answer(
                        wrapper.get("html", ""), period, fund_type
                    )
                    held = flows.get(period)
                    if held is None or held[3]["fetched_at"] < wrapper["fetched_at"]:
                        flows[period] = (relative, in_volume, content, wrapper, table)
                else:
                    year = int(wrapper.get("year"))
                    if (start and year < int(start[:4])) or (
                        end and year > int(end[:4])
                    ):
                        counts["out_of_range"] += 1
                        continue
                    events = parse_events(
                        wrapper.get("html", ""),
                        date.fromisoformat(wrapper["first"]),
                        date.fromisoformat(wrapper["last"]),
                    )
                    held_year = years.get(year)
                    if (
                        held_year is None
                        or held_year[3]["fetched_at"] < wrapper["fetched_at"]
                    ):
                        years[year] = (relative, in_volume, content, wrapper, events)
            except (FundHoldingsError, KeyError, TypeError, ValueError) as exc:
                counts["not_checked"] += 1
                problem(relative, str(exc))
    by_period: list[dict[str, Any]] = []
    by_year: list[dict[str, Any]] = []

    def place(relative: Path, in_volume: bool, content: bytes, wrapper: dict) -> Path:
        target = volume / relative
        if not in_volume:
            assert fallback is not None
            meta = (fallback / relative).with_suffix(".meta.json")
            sources.ensure_raw_file(
                target, content, _meta(meta, _meta_wrapper(wrapper))
            )
            counts["copied"] += 1
        return target

    for period, (relative, in_volume, content, wrapper, table) in sorted(flows.items()):
        target = place(relative, in_volume, content, wrapper)
        run = flow_run(db, period)
        seen = _first_seen(run, datetime.fromisoformat(wrapper["first_seen_at"]))
        raw = _raw_row(db, run, relative, target, wrapper, period, counts)
        written = write_flows(
            db,
            period,
            table,
            raw,
            first_seen_at=seen,
            available=available_date(db, period),
        )
        _finish(
            run,
            "success",
            written["classes"],
            {
                "raw_payload_id": raw.id,
                "raw_sha256": raw.sha256,
                "reread": True,
                **written,
            },
        )
        db.commit()
        counts["periods"] += 1
        counts["rows"] += written["classes"]
        for key in ("inserted", "updated", "removed", "unchanged"):
            counts[key] += written[key]
        by_period.append(
            {"period": period, "status": "success", "raw_sha256": raw.sha256, **written}
        )
    for year, (relative, in_volume, content, wrapper, events) in sorted(years.items()):
        target = place(relative, in_volume, content, wrapper)
        run = event_run(db, year)
        raw = _raw_row(db, run, relative, target, wrapper, str(year), counts)
        written = write_events(db, year, events, raw)
        _finish(
            run,
            "success",
            written["events"],
            {
                "raw_payload_id": raw.id,
                "raw_sha256": raw.sha256,
                "fetched_at": wrapper["fetched_at"],
                "reread": True,
                **written,
            },
        )
        db.commit()
        counts["years"] += 1
        counts["events"] += written["events"]
        for key in ("inserted", "updated", "removed", "unchanged"):
            counts[key] += written[key]
        by_year.append(
            {"year": year, "status": "success", "raw_sha256": raw.sha256, **written}
        )
    filled = refresh_available(db)
    db.commit()
    return {
        "status": "partial"
        if counts["unreadable"] or counts["not_checked"]
        else "success",
        "command": "reread",
        "requests": 0,
        "fallback_raw_dir": None if fallback is None else str(fallback),
        **{
            key: counts[key]
            for key in (
                "files",
                "other_files",
                "out_of_range",
                "unreadable",
                "not_checked",
                "copied",
                "raw_rows_added",
                "periods",
                "years",
                "rows",
                "events",
                "inserted",
                "updated",
                "removed",
                "unchanged",
            )
        },
        "problems": problems,
        "changed": counts["inserted"] + counts["updated"] + counts["removed"],
        "available_filled": filled,
        "by_period": by_period,
        "by_year": by_year,
        "duration_seconds": round(time.monotonic() - started, 1),
    }


def _meta_wrapper(wrapper: dict[str, Any]) -> dict[str, Any]:
    """``fund_holdings._meta``'s fallback fields from one of this module's answers."""

    return {
        "url": wrapper["url"],
        "period": wrapper.get("period") or str(wrapper.get("year")),
        "fetched_at": wrapper["fetched_at"],
    }


# --- coverage ----------------------------------------------------------------------


def coverage(db: Session) -> dict[str, Any]:
    """What the tables hold: classes, funds and NT$ size a period, events a kind."""

    require_tables(db)

    periods = db.execute(
        select(
            FundFlowMonthly.period,
            func.count(),
            func.count(func.distinct(FundFlowMonthly.fund_base_id)),
            func.sum(FundFlowMonthly.aum_twd),
        )
        .group_by(FundFlowMonthly.period)
        .order_by(FundFlowMonthly.period)
    ).all()
    events = db.execute(
        select(FundEvent.event, func.count())
        .group_by(FundEvent.event)
        .order_by(FundEvent.event)
    ).all()
    return {
        "status": "success",
        "command": "coverage",
        "periods": [
            {"period": p, "classes": n, "funds": f, "aum_twd": a}
            for p, n, f, a in periods
        ],
        "events": dict(events),
    }


# --- entry points ------------------------------------------------------------------


def _with_session(
    work: Callable[[Session], dict[str, Any]], db_path: Path | None
) -> dict[str, Any]:
    from app.db import SessionLocal

    refused = research_refusal(db_path)
    if refused is not None:
        return {"status": "refused", "error": refused}
    with SessionLocal() as db:
        try:
            return work(db)
        except ValueError as exc:
            db.rollback()
            return {"status": "failed", "error": str(exc)}


def run_backfill(
    start: str,
    end: str,
    feeds: list[str] | None = None,
    *,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """``worker.cli fund-flows backfill``: refused off the research DB."""

    return _with_session(lambda db: backfill(db, start, end, feeds=feeds), db_path)


def run_reread(
    fallback_raw_dir: str | None = None,
    start: str | None = None,
    end: str | None = None,
    *,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """``worker.cli fund-flows reread``: refused off the research DB."""

    return _with_session(
        lambda db: reread(db, fallback_raw_dir=fallback_raw_dir, start=start, end=end),
        db_path,
    )


def run_coverage(*, db_path: Path | None = None) -> dict[str, Any]:
    """``worker.cli fund-flows coverage``: read only; refused off the research DB."""

    return _with_session(coverage, db_path)
