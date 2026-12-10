"""Listed block trades of the research database (Issue #1436).

TWSE ``BFIAUU`` (鉅額交易日成交資訊, ``selectType=S``: 單一證券; the 股票組合
``M`` is not asked), one request a session from ``FIRST_DATE`` (「本資訊自民國94年
04月04日起開始提供」), into ``block_trades`` (#1428 decision 7572060615).

The sessions are the research DB's: the days with a TWSE bar of a stock,
``ipo`` or ETF in the range (``sbl_daytrade_backfill._sessions``); the source
answers a holiday ``stat`` OK with no rows, so the calendar never comes from it.
A day before today (Taipei) only: the day's trades are final after its close.

The answer's columns are read by name.  Three layouts are known (``LAYOUTS``):
without 交易別, with 交易別 and 交割期別, and with 交易別 only (the dates each
was used are in docs/DATA_SOURCES.md「鉅額交易」); a column a layout lacks is NULL.  Rows are stored one per row of the
answer (two trades can read the same; ``row_number`` is the position); the last
總計 row is not stored but checked: its shares are the rows' sum, its amount
within one dollar a row of theirs (the source rounds each row).  A code goes to
the TWSE instrument with a bar that day; without one ``instrument_id`` is NULL
and the published code and name are kept (``unmatched``, listed by code).

A session with no rows is a success with 0 rows, not a gap.  An answer that is
not ``stat`` OK, has another layout, another date (``date`` or the title), a row
of another length, a 總計 row not last or not adding up, a code that does not
read or a value that does not read as a non-negative number fails the session;
nothing of it is written.  ``LAYOUT_STOP_AFTER`` such sessions in a row stop the
run.  A blank or ``-`` cell is NULL; 0 stays 0.

Each session is one ``ingestion_runs`` row (``RUN_TYPE``, request key
``block_trades:<date>``): the manifest, with the raw payload, the layout and the
counts.  A session already ``success`` is not asked again; ``reapply`` rereads
its stored raw and rewrites the rows (``changed`` 0 when nothing differs), and
leaves the other sessions alone: no request, no run for a never-asked one.  A
failed session first rereads the answer it kept and is asked again only when
that does not read.  One commit a session, so a stopped run resumes.

Requests: at least ``REQUEST_INTERVAL_SECONDS`` apart on a host, none in the
quiet times of ``sbl_daytrade_backfill.quiet_wait_seconds`` (the run waits);
``ABORT_AFTER_FAILURES`` failed requests in a row stop it.  Only on the research
database (``quarterly_xbrl.research_refusal``), holding maintenance mode
(``worker.cli``).
"""

from __future__ import annotations

import re
import sys
import time
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from app.clock import utcnow
from app.models import BlockTrade, IngestionRun, RawPayload
from worker import pipeline, sources
from worker.quarterly_xbrl import research_refusal
from worker.sbl_daytrade_backfill import (
    _barred,
    _sessions,
    _taipei,
    quiet_wait_seconds,
    read_raw,
)
from worker.sources import OfficialDataError

ENDPOINT = "https://www.twse.com.tw/rwd/zh/block/BFIAUU"
# docs/DATA_SOURCES.md 鉅額交易: 2005-04-01 answers 「查詢日期小於094年04月04日」.
FIRST_DATE = date(2005, 4, 4)
SOURCE = "twse_bfiauu"
RAW_SOURCE = "twse"
EXCHANGE = "TWSE"

RUN_TYPE = "block_trades_day"
REQUEST_KEY = "block_trades:{day}"
REQUEST_INTERVAL_SECONDS = 3.5
ABORT_AFTER_FAILURES = 5
LAYOUT_STOP_AFTER = 5
MAX_LISTED = 200
PROGRESS_EVERY = 100

CODE, NAME, KIND, SETTLEMENT, PRICE, SHARES, AMOUNT = (
    "證券代號",
    "證券名稱",
    "交易別",
    "交割期別",
    "成交價",
    "成交股數",
    "成交金額",
)
# The known column lists, in order (#1428 回報第 3 節: 2005-04-04, 2010-01,
# 2016-01 and 2023-01 answers).
LAYOUTS: dict[tuple[str, ...], str] = {
    (CODE, NAME, PRICE, SHARES, AMOUNT): "no_kind",
    (CODE, NAME, KIND, SETTLEMENT, PRICE, SHARES, AMOUNT): "kind_settlement",
    (CODE, NAME, KIND, PRICE, SHARES, AMOUNT): "kind",
}
TOTAL = "總計"
NULL_CELLS = frozenset({"", "-", "--", "---"})
_ROC_DAY = re.compile(r"(\d{2,3})年(\d{1,2})月(\d{1,2})日")
_CODE = re.compile(r"[0-9A-Z]{1,20}")


class LayoutError(OfficialDataError):
    """The session's answer is not one this reads; nothing of it is written."""


class Refused(ValueError):
    """The command's arguments or database do not allow the run."""


def endpoint_of(day: date) -> str:
    """The URL asked (and kept in raw_payloads) for a session."""

    return f"{ENDPOINT}?date={day.strftime('%Y%m%d')}&selectType=S&response=json"


def fetch_official(endpoint: str) -> Any:
    return sources.fetch_json(endpoint)


# --- cells --------------------------------------------------------------------


def _text(cell: Any) -> str:
    if cell is None:
        return ""
    if isinstance(cell, bool):
        raise LayoutError(f"unreadable value {cell!r}")
    return str(cell).strip()


def number(cell: Any) -> float | None:
    """A non-negative number with thousands commas; blank or ``-`` is None."""

    text = _text(cell).replace(",", "")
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


def _label(cell: Any) -> str | None:
    """A text cell as written; blank is None."""

    text = _text(cell)
    if text in NULL_CELLS:
        return None
    if len(text) > 20:
        raise LayoutError(f"unreadable label {cell!r}")
    return text


# --- the answer ---------------------------------------------------------------


def parse(payload: Any, day: date) -> dict[str, Any]:
    """The session's rows and how the answer read; LayoutError when it does not."""

    if not isinstance(payload, dict):
        raise LayoutError("the answer is not a JSON object")
    if payload.get("stat") != "OK":
        raise LayoutError(f"stat {payload.get('stat')!r}")
    fields = payload.get("fields")
    layout = LAYOUTS.get(tuple(fields)) if isinstance(fields, list) else None
    if layout is None:
        raise LayoutError(f"unknown columns {fields!r}")
    if str(payload.get("date") or "") != day.strftime("%Y%m%d"):
        raise LayoutError(f"date {payload.get('date')!r} is not {day}")
    title = str(payload.get("title") or "")
    match = _ROC_DAY.search(title)
    try:
        titled = (
            date(int(match.group(1)) + 1911, int(match.group(2)), int(match.group(3)))
            if match
            else None
        )
    except ValueError:
        titled = None
    if titled != day:
        raise LayoutError(f"title {title!r} is not {day}")
    data = payload.get("data")
    if not isinstance(data, list):
        raise LayoutError("the answer has no data")
    at = {name: position for position, name in enumerate(fields)}

    def cell(row: list, name: str) -> Any:
        return row[at[name]] if name in at else None

    rows: list[dict[str, Any]] = []
    total: dict[str, Any] | None = None
    for position, row in enumerate(data):
        if not isinstance(row, list) or len(row) != len(fields):
            raise LayoutError(f"a row does not match the columns: {row!r}")
        code = _text(cell(row, CODE))
        if code == TOTAL:
            if position != len(data) - 1:
                raise LayoutError(f"a {TOTAL} row before the last: {row!r}")
            total = {
                "shares": whole(cell(row, SHARES)),
                "amount": number(cell(row, AMOUNT)),
            }
            continue
        if not _CODE.fullmatch(code):
            raise LayoutError(f"unreadable code {row!r}")
        name = _text(cell(row, NAME))
        if len(name) > 120:
            raise LayoutError(f"unreadable name {row!r}")
        rows.append(
            {
                "trade_date": day,
                "symbol": code,
                "name": name or None,
                "trade_kind": _label(cell(row, KIND)),
                "settlement": _label(cell(row, SETTLEMENT)),
                "price": number(cell(row, PRICE)),
                "shares": whole(cell(row, SHARES)),
                "amount": number(cell(row, AMOUNT)),
                "data_as_of": day,
            }
        )
    if total is not None:
        shares = sum(row["shares"] or 0 for row in rows)
        amount = sum(row["amount"] or 0 for row in rows)
        if total["shares"] != shares:
            raise LayoutError(f"{TOTAL} shares {total['shares']}, the rows {shares}")
        if total["amount"] is None or abs(total["amount"] - amount) > max(len(rows), 1):
            raise LayoutError(f"{TOTAL} amount {total['amount']}, the rows {amount}")
    return {"layout": layout, "rows": rows, "total": total}


# --- the database ---------------------------------------------------------------


def _day_run(db: Session, day: date, *, create: bool = True) -> IngestionRun | None:
    """The session's run; a new ``running`` one only when ``create``."""

    key = REQUEST_KEY.format(day=day.isoformat())
    run = db.scalar(select(IngestionRun).where(IngestionRun.request_key == key))
    if run is None and create:
        run = IngestionRun(
            run_type=RUN_TYPE,
            source=SOURCE,
            run_date=day,
            status="running",
            request_key=key,
            data_as_of=day.isoformat(),
            metadata_json={},
        )
        db.add(run)
        db.flush()
    return run


def write_day(
    db: Session, day: date, parsed: dict[str, Any], raw: RawPayload
) -> dict[str, Any]:
    """Make the session's rows the parsed ones; the counts."""

    kept = {
        (row.raw_payload_id, row.row_number): row
        for row in db.scalars(
            select(BlockTrade).where(
                BlockTrade.source == SOURCE, BlockTrade.trade_date == day
            )
        )
    }
    barred = _barred(db, EXCHANGE, day)
    counts: Counter[str] = Counter()
    unmatched: Counter[str] = Counter()
    nulls: Counter[str] = Counter()
    written = set()
    for number_, values in enumerate(parsed["rows"], start=1):
        instrument_id = barred.get(values["symbol"])
        if instrument_id is None:
            unmatched[values["symbol"]] += 1
        for name, value in values.items():
            if value is None and name not in {"name", "trade_kind", "settlement"}:
                nulls[name] += 1
        fields = {
            **values,
            "instrument_id": instrument_id,
            "source": SOURCE,
            "collected_at": raw.collected_at,
        }
        key = (raw.id, number_)
        written.add(key)
        row = kept.get(key)
        if row is None:
            db.add(BlockTrade(raw_payload_id=raw.id, row_number=number_, **fields))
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
        "unmatched": sum(unmatched.values()),
        "unmatched_codes": dict(sorted(unmatched.items())[:MAX_LISTED]),
        "nulls": dict(sorted(nulls.items())),
    }


# --- the run --------------------------------------------------------------------


def _progress(done: int, total: int, requests: int, started: float) -> None:
    print(
        f'{{"done": {done}, "of": {total}, "requests": {requests}, '
        f'"seconds": {round(time.monotonic() - started, 1)}}}',
        file=sys.stderr,
        flush=True,
    )


def _stored_raw(db: Session, run: IngestionRun) -> RawPayload | None:
    raw_id = (run.metadata_json or {}).get("raw_payload_id")
    return db.get(RawPayload, raw_id) if raw_id is not None else None


def backfill(
    db: Session,
    start: date | None = None,
    end: date | None = None,
    *,
    reapply: bool = False,
    max_requests: int | None = None,
    fetch: Callable[[str], Any] = fetch_official,
    now: Callable[[], datetime] = utcnow,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    if max_requests is not None and max_requests < 1:
        raise Refused("--max-requests must be 1 or more")
    if not inspect(db.get_bind()).has_table(BlockTrade.__tablename__):
        raise Refused("block_trades is missing: run init-db first")
    first = max(start or FIRST_DATE, FIRST_DATE)
    today = _taipei(now()).date()
    last = min(end or date.max, today - timedelta(days=1))
    if end is not None and start is not None and end < start:
        raise Refused("--end is before --start")
    sessions = _sessions(db, EXCHANGE, first, last) if first <= last else []
    if end is None and not sessions:
        raise Refused("the database has no TWSE bars from the start: give --end")
    started = time.monotonic()
    counts: dict[str, Any] = {
        "sessions": len(sessions),
        # Sessions asked for before FIRST_DATE: the source has none.
        "before_first_date": len(
            _sessions(db, EXCHANGE, start, FIRST_DATE - timedelta(days=1))
        )
        if start is not None and start < FIRST_DATE
        else 0,
        "done_before": 0,
        "requested": 0,
        "reapplied": 0,
        "not_reapplied": 0,
        "reread": 0,
        "success": 0,
        "empty_days": 0,
        "failed": 0,
        "failed_days": [],
        "stopped": None,
        "not_asked_after_stop": 0,
        "rows": 0,
        "inserted": 0,
        "updated": 0,
        "removed": 0,
        "unchanged": 0,
        "unmatched": 0,
        "unmatched_codes": Counter(),
        "layouts": {},
        "no_total_days": 0,
    }
    requests = 0
    failures_in_a_row = 0
    aborted = None
    streak: list[Any] = [0, None, None]  # count, first day, error
    for done, day in enumerate(sessions, start=1):
        if done % PROGRESS_EVERY == 0:
            _progress(done, len(sessions), requests, started)
        if counts["stopped"]:
            counts["not_asked_after_stop"] += 1
            continue
        # --reapply only rereads what was asked: a never-asked day gets no run.
        run = _day_run(db, day, create=not reapply)
        success = run is not None and run.status == "success"
        if success and not reapply:
            counts["done_before"] += 1
            continue
        if run is None or (reapply and not success):
            counts["not_reapplied"] += 1
            continue
        raw: RawPayload | None = None
        parsed = None
        try:
            stored = _stored_raw(db, run)
            if success or stored is not None:
                # A success under --reapply, or a failed day whose answer was
                # kept: read it again before asking again.
                if success and stored is None:
                    raise OfficialDataError("the stored session has no raw payload")
                try:
                    parsed = parse(read_raw(stored), day)
                    raw = stored
                    counts["reapplied" if success else "reread"] += 1
                except OfficialDataError:
                    if success:
                        raise
            if parsed is None:
                if max_requests is not None and requests >= max_requests:
                    aborted = f"--max-requests {max_requests} reached"
                    db.rollback()
                    break
                wait = quiet_wait_seconds(now())
                if wait > 0:
                    sleep(wait)
                endpoint = endpoint_of(day)
                requests += 1
                counts["requested"] += 1
                try:
                    payload = fetch(endpoint)
                except Exception as exc:  # the source's failure, never a crash
                    failures_in_a_row += 1
                    raise OfficialDataError(f"request failed: {exc}") from exc
                failures_in_a_row = 0
                captured = sources.capture_payload(
                    RAW_SOURCE, endpoint, payload, day.isoformat()
                )
                raw = pipeline._upsert_raw_payload(db, run, captured)
                parsed = parse(payload, day)
            written = write_day(db, day, parsed, raw)
        except OfficialDataError as exc:
            run.status = "failed"
            run.error = str(exc)
            run.finished_at = utcnow()
            # A success keeps its capture's id; a new capture that does not
            # read is kept for reading what came.
            metadata = {**(run.metadata_json or {}), "error": str(exc)}
            if raw is not None:
                metadata["raw_payload_id"] = raw.id
            run.metadata_json = metadata
            db.commit()
            counts["failed"] += 1
            if len(counts["failed_days"]) < MAX_LISTED:
                counts["failed_days"].append(
                    {"date": day.isoformat(), "error": str(exc)}
                )
            if isinstance(exc, LayoutError):
                if streak[0] == 0:
                    streak[1], streak[2] = day, str(exc)
                streak[0] += 1
                if streak[0] >= LAYOUT_STOP_AFTER:
                    counts["stopped"] = {
                        "reason": f"{streak[0]} sessions in a row did not read",
                        "first_date": streak[1].isoformat(),
                        "error": streak[2],
                    }
            else:
                streak = [0, None, None]
            if failures_in_a_row >= ABORT_AFTER_FAILURES:
                aborted = f"{failures_in_a_row} failed requests in a row"
                break
            continue
        streak = [0, None, None]
        run.status = "success"
        run.error = None
        run.records = written["rows"]
        run.finished_at = utcnow()
        run.metadata_json = {
            "raw_payload_id": raw.id,
            "source": SOURCE,
            "layout": parsed["layout"],
            "total": parsed["total"],
            **written,
        }
        db.commit()
        counts["success"] += 1
        if not written["rows"]:
            counts["empty_days"] += 1
        if written["rows"] and parsed["total"] is None:
            counts["no_total_days"] += 1
        layout = counts["layouts"].setdefault(
            parsed["layout"], {"days": 0, "first": None, "last": None}
        )
        layout["days"] += 1
        layout["first"] = layout["first"] or day.isoformat()
        layout["last"] = day.isoformat()
        for key in ("rows", "inserted", "updated", "removed", "unchanged", "unmatched"):
            counts[key] += written[key]
        counts["unmatched_codes"].update(written["unmatched_codes"])
    counts["changed"] = counts["inserted"] + counts["updated"] + counts["removed"]
    counts["unmatched_codes"] = dict(
        sorted(counts["unmatched_codes"].items())[:MAX_LISTED]
    )
    return {
        "status": (
            "partial" if counts["failed"] or aborted or counts["stopped"] else "success"
        ),
        "start": first.isoformat(),
        "end": (sessions[-1] if sessions else last).isoformat(),
        "requests": requests,
        "aborted": aborted,
        **counts,
        "duration_seconds": round(time.monotonic() - started, 1),
    }


def run_block_trades_backfill(
    start: str | None = None,
    end: str | None = None,
    *,
    reapply: bool = False,
    max_requests: int | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """``worker.cli block-trades backfill``: refused off the research DB."""

    refused = research_refusal(db_path)
    if refused is not None:
        return {"status": "refused", "error": refused}
    try:
        first = date.fromisoformat(start) if start else None
        last = date.fromisoformat(end) if end else None
    except ValueError as exc:
        return {"status": "refused", "error": str(exc)}
    from app.db import SessionLocal

    previous = sources.set_minimum_host_interval(REQUEST_INTERVAL_SECONDS)
    try:
        with SessionLocal() as db:
            try:
                return backfill(
                    db, first, last, reapply=reapply, max_requests=max_requests
                )
            except Refused as exc:
                db.rollback()
                return {"status": "refused", "error": str(exc)}
    finally:
        sources.set_minimum_host_interval(previous)
