"""Securities lending trades and fee changes of the research database (Issue #1328).

Two feeds, one ``securities-lending trades-backfill`` command (#1326 decision
7460105996):

- ``trades``: TWSE ``t13sa710`` (歷史借券成交明細), one request a month from
  ``TRADES_FIRST_DATE``, into ``securities_lending_trades``: every 定價／競價／議借
  trade of the TWSE securities lending system, listed and OTC securities.
- ``fee-changes``: TWSE ``TWTBCU`` (議借費率異動申報明細), one request a trade month
  from ``FEE_CHANGES_FIRST_DATE`` with ``paging=-1`` (the page pages on the server:
  without it only the first 10 rows come), into ``securities_lending_fee_changes``.

A month asks from its first day (or the feed's first day) to its last day, or to
yesterday (Taipei) for the current month.  Rows are stored one per row of the
answer (two trades can read the same; ``row_number`` is the position): nothing
is merged, summed or guessed.  A code goes to the instrument whose bars hold the
row's trade date (``fund_holdings.Matcher``: stocks, ``ipo`` and ETFs, the
``code_reuse`` ranges excluded); without one ``instrument_id`` is NULL and the
published code and name are kept (``unmatched``, ``ambiguous``, ``code_reuse``
counted).

A ``t13sa710`` answer whose row count looks capped (``cap_signs``: the 成交總筆數
note missing or not the row count, a multiple of ``ROUND_ROWS``, or the same count
as another month from ``SAME_COUNT_FROM`` rows) is asked again by trade type
(``F``, ``C``, ``N``) and the three answers are kept instead; a part that still
looks capped fails the month.  A ``TWTBCU`` answer whose ``total`` is not its row
count fails the month.

Each feed and month is one ``ingestion_runs`` row (``RUN_TYPE``, request key
``securities_lending:<feed>:<YYYY-MM>``): the manifest, with the raw payloads,
the asked end and the counts.  A month already ``success`` up to its last day is
not asked again (``done_before``); one asked before its end (the current month)
is.  ``force`` asks the months again (``TWTBCU`` keeps adding changes to the
trades of a month while they are open); ``reapply`` rereads the stored raw and
rewrites the rows, 0 requests, ``changed 0`` when nothing differs.  One commit a
feed and month, so a stopped run resumes.

An answer that is not ``stat`` OK, has other columns, other dates in its title,
a row of another length, a trade date outside the asked range, a value that does
not read, or an unknown trade type or mark fails the month; nothing of it is
written.  ``LAYOUT_STOP_AFTER`` such months in a row stop the feed.  A blank cell
is NULL; 0 stays 0.

Requests: at least ``REQUEST_INTERVAL_SECONDS`` apart on a host, none in the
quiet times of ``sbl_daytrade_backfill.quiet_wait_seconds`` (the run waits);
``ABORT_AFTER_FAILURES`` failed requests in a row stop it.  Only on the research
database (``quarterly_xbrl.research_refusal``), holding maintenance mode
(``worker.cli``).
"""

from __future__ import annotations

import calendar
import re
import sys
import time
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable

from sqlalchemy import func, inspect, select
from sqlalchemy.orm import Session

from app.clock import utcnow
from app.models import (
    IngestionRun,
    MarketBar,
    RawPayload,
    SecuritiesLendingFeeChange,
    SecuritiesLendingTrade,
)
from worker import pipeline, sources, t05st02_raw
from worker.fund_holdings import SLACK_DAYS, Matcher
from worker.quarterly_xbrl import research_refusal
from worker.sbl_daytrade_backfill import _taipei, quiet_wait_seconds, read_raw
from worker.sources import OfficialDataError

T13SA710_ENDPOINT = "https://www.twse.com.tw/rwd/zh/lending/t13sa710"
TWTBCU_ENDPOINT = "https://www.twse.com.tw/rwd/zh/lending/TWTBCU"
# docs/DATA_SOURCES.md 各來源最早可得 (#1326): 「本資訊自民國93年11月22日起提供」,
# 「自103年06月30日起提供」.
TRADES_FIRST_DATE = date(2004, 11, 22)
FEE_CHANGES_FIRST_DATE = date(2014, 6, 30)

RUN_TYPE = "securities_lending_month"
REQUEST_KEY = "securities_lending:{feed}:{month}"
REQUEST_INTERVAL_SECONDS = 3.5
ABORT_AFTER_FAILURES = 5
LAYOUT_STOP_AFTER = 5
MAX_LISTED = 200
PROGRESS_EVERY = 12
# Signs of a capped t13sa710 answer (#1326 decision 7460105996 point 3).
ROUND_ROWS = 1000
SAME_COUNT_FROM = 1000
TRADE_TYPES = {"定價": "fixed", "競價": "auction", "議借": "negotiated"}
SPLIT_TYPES = (("F", "fixed"), ("C", "auction"), ("N", "negotiated"))
CHANGED_MARKS = {"": False, "**": True}

TRADE_FIELDS = (
    "成交日期",
    "證券代號名稱",
    "交易方式",
    "成交數量(交易單位)",
    "成交費率",
    "成交日收盤價",
    "約定還券日期",
    "約定借券天數",
    "費率異動",
)
FEE_CHANGE_FIELDS = ("成交日期", "異動日期", "標的代號名稱", "異動後費率", "異動前費率")
NULL_CELLS = frozenset({"", "-", "--", "---"})
_ROC_DAY = re.compile(r"(\d{2,3})年(\d{1,2})月(\d{1,2})日")
_STATED = re.compile(r"成交總筆數：\s*([\d,]+)\s*筆")
_SECURITY = re.compile(r"([0-9A-Z]+)(?:\s+(.*))?")


class LayoutError(OfficialDataError):
    """The month's answer is not one this reads; nothing of the month is written."""


class Refused(ValueError):
    """The command's arguments or database do not allow the run."""


@dataclass(frozen=True)
class Feed:
    name: str
    first_date: date
    endpoint: str
    table: type
    source: str  # the rows' source


FEEDS: dict[str, Feed] = {
    feed.name: feed
    for feed in (
        Feed(
            "trades",
            TRADES_FIRST_DATE,
            T13SA710_ENDPOINT,
            SecuritiesLendingTrade,
            "twse_t13sa710",
        ),
        Feed(
            "fee-changes",
            FEE_CHANGES_FIRST_DATE,
            TWTBCU_ENDPOINT,
            SecuritiesLendingFeeChange,
            "twse_twtbcu",
        ),
    )
}
RAW_SOURCE = "twse"


def endpoint_of(feed: str, start: date, end: date, trade_type: str = "") -> str:
    """The URL asked (and kept in raw_payloads) for a feed's date range."""

    first, last = start.strftime("%Y%m%d"), end.strftime("%Y%m%d")
    if feed == "trades":
        return (
            f"{T13SA710_ENDPOINT}?startDate={first}&endDate={last}"
            f"&tradeType={trade_type}&stockNo=&response=json"
        )
    if feed == "fee-changes":
        return (
            f"{TWTBCU_ENDPOINT}?startDate={first}&endDate={last}"
            "&stockNo=&response=json&paging=-1"
        )
    raise ValueError(f"unknown feed {feed}")


def fetch_official(endpoint: str) -> Any:
    return sources.fetch_json(endpoint)


# --- months -------------------------------------------------------------------


def parse_month(text: str) -> date:
    """``YYYY-MM`` to the month's first day."""

    match = re.fullmatch(r"(\d{4})-(\d{2})", text or "")
    if not match or not 1 <= int(match.group(2)) <= 12:
        raise Refused(f"{text!r} is not a month YYYY-MM")
    return date(int(match.group(1)), int(match.group(2)), 1)


def month_end(first: date) -> date:
    return first.replace(day=calendar.monthrange(first.year, first.month)[1])


def months(start: date, end: date) -> list[date]:
    out, at = [], start.replace(day=1)
    while at <= end:
        out.append(at)
        at = month_end(at) + timedelta(days=1)
    return out


# --- cells --------------------------------------------------------------------


def _text(cell: Any) -> str:
    if cell is None:
        return ""
    if isinstance(cell, bool):
        raise LayoutError(f"unreadable value {cell!r}")
    return str(cell).strip()


def number(cell: Any) -> float | None:
    """A non-negative number; a ``%`` suffix dropped; blank or ``-`` is None."""

    text = _text(cell).replace(",", "")
    if text.endswith("%"):
        text = text[:-1].strip()
    if text in NULL_CELLS:
        return None
    try:
        value = float(text)
    except ValueError as exc:
        raise LayoutError(f"unreadable value {cell!r}") from exc
    if value != value or value in (float("inf"), float("-inf")) or value < 0:
        raise LayoutError(f"unreadable value {cell!r}")
    return value


def whole(cell: Any) -> int | None:
    value = number(cell)
    if value is None:
        return None
    if not value.is_integer():
        raise LayoutError(f"unreadable whole number {cell!r}")
    return int(value)


def roc_day(cell: Any) -> date | None:
    """``093年11月22日`` to 2004-11-22; blank is None."""

    text = _text(cell)
    if text in NULL_CELLS:
        return None
    match = _ROC_DAY.fullmatch(text)
    if not match:
        raise LayoutError(f"unreadable date {cell!r}")
    try:
        return date(
            int(match.group(1)) + 1911, int(match.group(2)), int(match.group(3))
        )
    except ValueError as exc:
        raise LayoutError(f"unreadable date {cell!r}") from exc


def security(cell: Any) -> tuple[str, str | None]:
    """``2881 富邦金`` (TWTBCU: two spaces) to (code, name)."""

    match = _SECURITY.fullmatch(_text(cell))
    if not match:
        raise LayoutError(f"unreadable security {cell!r}")
    name = (match.group(2) or "").strip()
    if len(match.group(1)) > 20 or len(name) > 120:
        raise LayoutError(f"unreadable security {cell!r}")
    return match.group(1), name or None


# --- answers ------------------------------------------------------------------


@dataclass
class Answer:
    rows: list[dict[str, Any]]
    stated: int | None  # 成交總筆數 (t13sa710) or total (TWTBCU); None: not given


def _body(payload: Any, fields: tuple[str, ...], start: date, end: date) -> list:
    if not isinstance(payload, dict):
        raise LayoutError("the answer is not a JSON object")
    if payload.get("stat") != "OK":
        raise LayoutError(f"stat {payload.get('stat')!r}")
    if (
        not isinstance(payload.get("fields"), list)
        or tuple(payload["fields"]) != fields
    ):
        raise LayoutError(f"unknown columns {payload.get('fields')!r}")
    title = str(payload.get("title") or "")
    days = [roc_day(match.group(0)) for match in _ROC_DAY.finditer(title)]
    if days[:2] != [start, end]:
        raise LayoutError(f"title {title!r} is not {start}～{end}")
    data = payload.get("data")
    if not isinstance(data, list):
        raise LayoutError("the answer has no data")
    for row in data:
        if not isinstance(row, list) or len(row) != len(fields):
            raise LayoutError(f"a row does not match the columns: {row!r}")
    return data


def _in_range(day: date | None, start: date, end: date, row: list) -> date:
    if day is None or not start <= day <= end:
        raise LayoutError(f"trade date outside {start}～{end}: {row!r}")
    return day


def _stated(notes: Any) -> int | None:
    for note in notes if isinstance(notes, list) else [notes]:
        match = _STATED.search(str(note or ""))
        if match:
            return int(match.group(1).replace(",", ""))
    return None


def parse_trades(payload: Any, start: date, end: date) -> Answer:
    rows = []
    for row in _body(payload, TRADE_FIELDS, start, end):
        trade_date = _in_range(roc_day(row[0]), start, end, row)
        symbol, name = security(row[1])
        trade_type = TRADE_TYPES.get(_text(row[2]))
        if trade_type is None:
            raise LayoutError(f"unknown trade type {row[2]!r}")
        mark = _text(row[8])
        if mark not in CHANGED_MARKS:
            raise LayoutError(f"unknown fee change mark {row[8]!r}")
        rows.append(
            {
                "trade_date": trade_date,
                "symbol": symbol,
                "name": name,
                "trade_type": trade_type,
                "quantity": whole(row[3]),
                "fee_rate": number(row[4]),
                "close_price": number(row[5]),
                "return_date": roc_day(row[6]),
                "days": whole(row[7]),
                "fee_changed": CHANGED_MARKS[mark],
                "data_as_of": trade_date,
            }
        )
    return Answer(rows, _stated(payload.get("notes")))


def parse_fee_changes(payload: Any, start: date, end: date) -> Answer:
    rows = []
    for row in _body(payload, FEE_CHANGE_FIELDS, start, end):
        trade_date = _in_range(roc_day(row[0]), start, end, row)
        change_date = roc_day(row[1])
        if change_date is None:
            raise LayoutError(f"a change without its date: {row!r}")
        symbol, name = security(row[2])
        rows.append(
            {
                "trade_date": trade_date,
                "change_date": change_date,
                "symbol": symbol,
                "name": name,
                "rate_after": number(row[3]),
                "rate_before": number(row[4]),
                "data_as_of": change_date,
            }
        )
    total = payload.get("total")
    stated = None
    if total is not None and total != "":
        try:
            stated = int(str(total).replace(",", ""))
        except ValueError as exc:
            raise LayoutError(f"unreadable total {total!r}") from exc
    return Answer(rows, stated)


PARSERS: dict[str, Callable[[Any, date, date], Answer]] = {
    "trades": parse_trades,
    "fee-changes": parse_fee_changes,
}


def cap_signs(answer: Answer, other_counts: Iterable[int] = ()) -> list[str]:
    """Why a t13sa710 answer may have been cut short; empty when none."""

    count = len(answer.rows)
    signs = []
    if answer.stated is None:
        signs.append("no 成交總筆數")
    elif answer.stated != count:
        signs.append(f"成交總筆數 {answer.stated}, {count} rows came")
    if count and count % ROUND_ROWS == 0:
        signs.append(f"{count} rows, a multiple of {ROUND_ROWS}")
    if count >= SAME_COUNT_FROM and count in set(other_counts):
        signs.append(f"{count} rows, as many as another month")
    return signs


# --- the database ---------------------------------------------------------------


def _month_run(db: Session, feed: str, month: date) -> IngestionRun:
    key = REQUEST_KEY.format(feed=feed, month=month.strftime("%Y-%m"))
    run = db.scalar(select(IngestionRun).where(IngestionRun.request_key == key))
    if run is None:
        run = IngestionRun(
            run_type=RUN_TYPE,
            source=feed,
            run_date=month,
            status="running",
            request_key=key,
            data_as_of=month.strftime("%Y-%m"),
            metadata_json={},
        )
        db.add(run)
        db.flush()
    return run


def _counts_of_other_months(db: Session, month: date) -> list[int]:
    """Row counts of the other ``trades`` months stored in one answer."""

    out = []
    for run in db.scalars(
        select(IngestionRun).where(
            IngestionRun.run_type == RUN_TYPE,
            IngestionRun.source == "trades",
            IngestionRun.status == "success",
            IngestionRun.run_date != month,
        )
    ):
        meta = run.metadata_json or {}
        if not meta.get("split") and isinstance(meta.get("rows"), int):
            out.append(meta["rows"])
    return out


def write_month(
    db: Session,
    feed: Feed,
    start: date,
    end: date,
    parts: list[tuple[RawPayload, Answer]],
    matcher: Matcher,
    last_bar: date | None,
) -> dict[str, Any]:
    """Make the feed's rows of ``start``～``end`` the parsed ones; the counts.

    A row traded after ``last_bar`` (the database's last bar) plus
    ``SLACK_DAYS`` is not matched: no instrument has bars there yet, so it is
    counted ``after_last_bar``, not ``unmatched``; ``--reapply`` matches it once
    the bars reach it.
    """

    model = feed.table
    kept = {
        (row.raw_payload_id, row.row_number): row
        for row in db.scalars(
            select(model).where(
                model.source == feed.source,
                model.trade_date >= start,
                model.trade_date <= end,
            )
        )
    }
    counts: Counter[str] = Counter()
    match_counts: Counter[str] = Counter()
    unmatched: Counter[str] = Counter()
    types: Counter[str] = Counter()
    nulls: Counter[str] = Counter()
    written = set()
    for raw, answer in parts:
        for number_, values in enumerate(answer.rows, start=1):
            if last_bar is None or values["trade_date"] > last_bar + timedelta(
                days=SLACK_DAYS
            ):
                instrument_id, how = None, "after_last_bar"
            else:
                instrument_id, how = matcher.match(
                    values["symbol"], values["trade_date"]
                )
            match_counts[how] += 1
            # unmatched, ambiguous and code_reuse: listed by code.
            if instrument_id is None and how != "after_last_bar":
                unmatched[values["symbol"]] += 1
            if "trade_type" in values:
                types[values["trade_type"]] += 1
                if values["fee_changed"]:
                    counts["fee_changed"] += 1
            for name, value in values.items():
                if value is None and name != "name":
                    nulls[name] += 1
            fields = {
                **values,
                "instrument_id": instrument_id,
                "source": feed.source,
                "collected_at": raw.collected_at,
            }
            key = (raw.id, number_)
            written.add(key)
            row = kept.get(key)
            if row is None:
                db.add(model(raw_payload_id=raw.id, row_number=number_, **fields))
                counts["inserted"] += 1
            elif any(getattr(row, name) != value for name, value in fields.items()):
                for name, value in fields.items():
                    setattr(row, name, value)
                counts["updated"] += 1
            else:
                counts["unchanged"] += 1
    for key, row in kept.items():
        if key not in written:
            db.delete(row)
            counts["removed"] += 1
    return {
        "rows": len(written),
        "inserted": counts["inserted"],
        "updated": counts["updated"],
        "removed": counts["removed"],
        "unchanged": counts["unchanged"],
        "matched": match_counts["matched"],
        "unmatched": match_counts["unmatched"],
        "ambiguous": match_counts["ambiguous"],
        "code_reuse": match_counts["code_reuse"],
        "after_last_bar": match_counts["after_last_bar"],
        "unmatched_codes": dict(sorted(unmatched.items())[:MAX_LISTED]),
        "trade_types": dict(sorted(types.items())),
        "fee_changed": counts["fee_changed"],
        "nulls": dict(sorted(nulls.items())),
    }


# --- the run --------------------------------------------------------------------


def _empty_counts(feed: Feed) -> dict[str, Any]:
    return {
        "months": 0,
        "not_published": 0,
        "done_before": 0,
        "requested": 0,
        "reapplied": 0,
        "not_reapplied": 0,
        "split_months": [],
        "success": 0,
        "failed": 0,
        "failed_months": [],
        "stopped": None,
        "not_asked_after_stop": 0,
        "rows": 0,
        "inserted": 0,
        "updated": 0,
        "removed": 0,
        "unchanged": 0,
        "unmatched": 0,
        "ambiguous": 0,
        "code_reuse": 0,
        "after_last_bar": 0,
        "trade_types": Counter(),
        "fee_changed": 0,
        "first_date": feed.first_date.isoformat(),
    }


def _progress(done: int, total: int, requests: int, started: float) -> None:
    print(
        f'{{"done": {done}, "of": {total}, "requests": {requests}, '
        f'"seconds": {round(time.monotonic() - started, 1)}}}',
        file=sys.stderr,
        flush=True,
    )


def _last_bar(db: Session) -> date | None:
    value = db.scalar(select(func.max(MarketBar.trading_date)))
    return t05st02_raw.as_day(value) if value is not None else None


def backfill(
    db: Session,
    first_month: date | None = None,
    last_month: date | None = None,
    *,
    feeds: list[str] | None = None,
    force: bool = False,
    reapply: bool = False,
    max_requests: int | None = None,
    reuse: Iterable[t05st02_raw.Reuse] | None = None,
    fetch: Callable[[str], Any] = fetch_official,
    now: Callable[[], datetime] = utcnow,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    if force and reapply:
        raise Refused("--force asks again and --reapply never asks: pick one")
    if max_requests is not None and max_requests < 1:
        raise Refused("--max-requests must be 1 or more")
    names = list(dict.fromkeys(feeds or FEEDS))
    unknown = [name for name in names if name not in FEEDS]
    if unknown:
        raise Refused(f"unknown feeds {unknown}; known: {list(FEEDS)}")
    for feed in FEEDS.values():
        if not inspect(db.get_bind()).has_table(feed.table.__tablename__):
            raise Refused(f"{feed.table.__tablename__} is missing: run init-db first")
    last_bar = _last_bar(db)
    if last_month is None:
        if last_bar is None:
            raise Refused("the database has no bars: give --to")
        last_month = last_bar.replace(day=1)
    if first_month is None:
        first_month = min(FEEDS[name].first_date for name in names).replace(day=1)
    if last_month < first_month:
        raise Refused("--to is before --from")
    started = time.monotonic()
    yesterday = _taipei(now()).date() - timedelta(days=1)
    result = {name: _empty_counts(FEEDS[name]) for name in names}
    plan: list[tuple[date, str, date, date]] = []
    for month in months(first_month, last_month):
        for name in names:
            feed = FEEDS[name]
            counts = result[name]
            counts["months"] += 1
            start = max(month, feed.first_date)
            end = min(month_end(month), yesterday)
            if month_end(month) < feed.first_date or end < start:
                counts["not_published"] += 1
                continue
            plan.append((month, name, start, end))
    matcher = Matcher(db, t05st02_raw.load_reuse() if reuse is None else reuse)
    requests = 0
    failures_in_a_row = 0
    aborted = None
    layout_streak: dict[str, list[Any]] = {}  # feed -> [count, first month, error]
    for done, (month, name, start, end) in enumerate(plan, start=1):
        if done % PROGRESS_EVERY == 0:
            _progress(done, len(plan), requests, started)
        feed = FEEDS[name]
        counts = result[name]
        if counts["stopped"]:
            counts["not_asked_after_stop"] += 1
            continue
        run = _month_run(db, name, month)
        meta = run.metadata_json or {}
        success = run.status == "success"
        whole_month = success and meta.get("end") == month_end(month).isoformat()
        if reapply:
            if not success:
                counts["not_reapplied"] += 1
                continue
        elif whole_month and not force:
            counts["done_before"] += 1
            continue
        if max_requests is not None and requests >= max_requests and not reapply:
            aborted = f"--max-requests {max_requests} reached"
            break
        parts: list[tuple[RawPayload, Answer]] = []
        kept_raw_ids: list[int] = []
        split = False

        def ask(trade_type: str = "") -> tuple[RawPayload, Answer]:
            nonlocal requests, failures_in_a_row
            wait = quiet_wait_seconds(now())
            if wait > 0:
                sleep(wait)
            endpoint = endpoint_of(name, start, end, trade_type)
            requests += 1
            counts["requested"] += 1
            try:
                payload = fetch(endpoint)
            except Exception as exc:  # the source's failure, never a crash
                failures_in_a_row += 1
                raise OfficialDataError(f"request failed: {exc}") from exc
            failures_in_a_row = 0
            captured = sources.capture_payload(
                RAW_SOURCE, endpoint, payload, end.isoformat()
            )
            raw = pipeline._upsert_raw_payload(db, run, captured)
            kept_raw_ids.append(raw.id)
            return raw, PARSERS[name](payload, start, end)

        try:
            if reapply:
                start = date.fromisoformat(meta["start"])
                end = date.fromisoformat(meta["end"])
                for raw_id in meta.get("raw_payload_ids") or []:
                    raw = db.get(RawPayload, raw_id)
                    if raw is None:
                        raise OfficialDataError(f"raw payload {raw_id} is missing")
                    parts.append((raw, PARSERS[name](read_raw(raw), start, end)))
                if not parts:
                    raise OfficialDataError("the stored month has no raw payload")
                split = bool(meta.get("split"))
                counts["reapplied"] += 1
            elif name == "trades":
                whole_answer = ask()
                signs = cap_signs(whole_answer[1], _counts_of_other_months(db, month))
                if not signs:
                    parts.append(whole_answer)
                else:
                    split = True
                    counts["split_months"].append(
                        {"month": month.strftime("%Y-%m"), "signs": signs}
                    )
                    for code, trade_type in SPLIT_TYPES:
                        part = ask(code)
                        part_signs = cap_signs(part[1])
                        if part_signs:
                            raise LayoutError(
                                f"tradeType {code} still looks capped: "
                                + "; ".join(part_signs)
                            )
                        other = {row["trade_type"] for row in part[1].rows} - {
                            trade_type
                        }
                        if other:
                            raise LayoutError(
                                f"tradeType {code} gave {sorted(other)} rows"
                            )
                        parts.append(part)
                    stated = whole_answer[1].stated
                    got = sum(len(answer.rows) for _raw, answer in parts)
                    if stated is not None and got != stated:
                        raise LayoutError(
                            f"the three trade types gave {got} rows, "
                            f"成交總筆數 {stated}"
                        )
            else:
                whole_answer = ask()
                answer = whole_answer[1]
                if answer.stated != len(answer.rows):
                    raise LayoutError(
                        f"total {answer.stated}, {len(answer.rows)} rows came"
                    )
                parts.append(whole_answer)
            written = write_month(db, feed, start, end, parts, matcher, last_bar)
        except OfficialDataError as exc:
            run.status = "failed"
            run.error = str(exc)
            run.finished_at = utcnow()
            # A success's raw ids stay; the captures that came are kept for
            # reading what came.
            metadata = {**meta, "error": str(exc)}
            if kept_raw_ids:
                metadata["failed_raw_payload_ids"] = kept_raw_ids
            run.metadata_json = metadata
            db.commit()
            counts["failed"] += 1
            if len(counts["failed_months"]) < MAX_LISTED:
                counts["failed_months"].append(
                    {"month": month.strftime("%Y-%m"), "error": str(exc)}
                )
            if isinstance(exc, LayoutError):
                streak = layout_streak.setdefault(name, [0, month, str(exc)])
                streak[0] += 1
                if streak[0] >= LAYOUT_STOP_AFTER:
                    counts["stopped"] = {
                        "reason": f"{streak[0]} months in a row did not read",
                        "first_month": streak[1].strftime("%Y-%m"),
                        "error": streak[2],
                    }
            else:
                layout_streak.pop(name, None)
            if failures_in_a_row >= ABORT_AFTER_FAILURES:
                aborted = f"{failures_in_a_row} failed requests in a row"
                break
            continue
        layout_streak.pop(name, None)
        run.status = "success"
        run.error = None
        run.records = written["rows"]
        run.finished_at = utcnow()
        run.metadata_json = {
            "source": feed.source,
            "start": start.isoformat(),
            "end": end.isoformat(),
            "split": split,
            "raw_payload_ids": [raw.id for raw, _answer in parts],
            **written,
        }
        db.commit()
        counts["success"] += 1
        for key in (
            "rows",
            "inserted",
            "updated",
            "removed",
            "unchanged",
            "unmatched",
            "ambiguous",
            "code_reuse",
            "after_last_bar",
            "fee_changed",
        ):
            counts[key] += written[key]
        counts["trade_types"].update(written["trade_types"])
    for counts in result.values():
        counts["changed"] = counts["inserted"] + counts["updated"] + counts["removed"]
        counts["trade_types"] = dict(sorted(counts["trade_types"].items()))
    failed = sum(counts["failed"] for counts in result.values())
    stopped = any(counts["stopped"] for counts in result.values())
    return {
        "status": "partial" if failed or aborted or stopped else "success",
        "from": first_month.strftime("%Y-%m"),
        "to": last_month.strftime("%Y-%m"),
        "requests": requests,
        "aborted": aborted,
        "changed": sum(counts["changed"] for counts in result.values()),
        "feeds": result,
        "duration_seconds": round(time.monotonic() - started, 1),
    }


def run_trades_backfill(
    first: str | None = None,
    last: str | None = None,
    *,
    feeds: list[str] | None = None,
    force: bool = False,
    reapply: bool = False,
    max_requests: int | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """``worker.cli securities-lending trades-backfill``: refused off the research DB."""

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
                    force=force,
                    reapply=reapply,
                    max_requests=max_requests,
                )
            except Refused as exc:
                db.rollback()
                return {"status": "refused", "error": str(exc)}
    finally:
        sources.set_minimum_host_interval(previous)
