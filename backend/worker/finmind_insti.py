"""TPEx institutional net buys 2007-04-23..2014-11-28 of the research DB, from FinMind (Issue #1755).

The official ``insti/dailyTrade`` starts on 2014-12-01.  FinMind's
``TaiwanStockInstitutionalInvestorsBuySell`` (anonymous, the Free plan) has the
years before: one GET a stock, ``buy`` and ``sell`` in shares by investor.  The
user agreed on conditions (#1 decision 7949893241): the research DB only, "FinMind"
credited, no redistribution of the raw.  The foreign figures were compared with
the official foreign holdings (docs/DATA_SOURCES.md); the investment trust and
dealer ones have no official value to compare with.

Three steps (``worker.cli finmind-insti``):

- ``plan`` reads the DB: the TPEx stocks with a bar in the range, to
  ``DIR/targets.json``.
- ``fetch`` never opens the DB: each answer goes to ``DIR/raw/<symbol>.json``, each
  request to ``DIR/requests.jsonl``.  A stock with an answer is not asked again.  No
  retry: 401/402/403/429 stop the run at once, ``ABORT_AFTER_FAILURES`` failures in
  a row stop it, and the next run asks what is missing.
- ``apply`` writes ``finmind_institutional_daily``, a table of its own (decision
  7968712030): ``chip_snapshots`` is never read or written, so what reads the
  official figures reads the same before and after.  No request.

What ``apply`` never does: write a day from ``OFFICIAL_FIRST_DATE`` on, or a day
without a TPEx bar (a stock that moved to TWSE goes on in the same answer).  A day FinMind has no row for
stays empty: it can be a day without a trade or a hole in FinMind, so it is
counted (``no_row_days``) and never 0.
"""

from __future__ import annotations

import json
import math
import os
import time
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from app.clock import utcnow
from app.models import (
    FinmindInstitutionalDaily,
    IngestionRun,
    Instrument,
    MarketBar,
)
from worker import pipeline, sources
from worker.quarterly_xbrl import research_refusal
from worker.sources import OfficialDataError
from worker.us_index_bars import ENDPOINT

SOURCE = "finmind"
DATASET = "TaiwanStockInstitutionalInvestorsBuySell"
EXCHANGE = "TPEx"
FIRST_DATE = date(2007, 4, 23)  # the first TPEx bar of the research DB
OFFICIAL_FIRST_DATE = date(2014, 12, 1)
LAST_DATE = date(2014, 11, 28)
RUN_TYPE = "finmind_insti"
REQUEST_KEY = "finmind_insti:{symbol}"
# 248 requests an hour: under the 250 of the task, and the anonymous quota is 300.
REQUEST_INTERVAL_SECONDS = 14.5
ABORT_AFTER_FAILURES = 3
STOP_STATUSES = frozenset({401, 402, 403, 429})
TAIPEI = timezone(timedelta(hours=8))
# Taipei minutes of the day: the US index and AI list runs, the production daily.
QUIET_MINUTES = ((7 * 60, 8 * 60 + 50), (21 * 60 + 15, 23 * 60 + 30))
EVEN_HOUR_MARGIN = 10
MAX_LISTED = 100

FOREIGN = frozenset({"Foreign_Investor", "Foreign_Dealer_Self"})
TRUST = frozenset({"Investment_Trust"})
DEALER_TOTAL = frozenset({"Dealer"})  # the only dealer row before 2014-12
DEALER_PARTS = frozenset({"Dealer_self", "Dealer_Hedging"})
NAMES = FOREIGN | TRUST | DEALER_TOTAL | DEALER_PARTS
FIELDS = ("foreign_net_shares", "trust_net_shares", "dealer_net_shares")


class Refused(Exception):
    """The step may not run as asked.

    ``apply`` commits stock by stock, so one raised at a later stock leaves the
    earlier ones written; the next run goes on from there.
    """


class RequestStopped(OfficialDataError):
    """FinMind refused the request (a limit, a login or a paid plan)."""


@dataclass(frozen=True)
class Flow:
    """One day of a stock: net shares, None where FinMind has no such row."""

    foreign_net_shares: int | None
    trust_net_shares: int | None
    dealer_net_shares: int | None
    largest: int  # the largest single buy or sell


def request_url(symbol: str) -> str:
    query = {
        "dataset": DATASET,
        "data_id": symbol,
        "start_date": FIRST_DATE.isoformat(),
        "end_date": LAST_DATE.isoformat(),
    }
    return f"{ENDPOINT}?{urlencode(query)}"


def _count(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise OfficialDataError(f"{label} is not a number: {value!r}")
    # json reads NaN and Infinity, which int() cannot take.
    if isinstance(value, float) and not math.isfinite(value):
        raise OfficialDataError(f"{label} is not a number: {value!r}")
    if value < 0 or value != int(value):
        raise OfficialDataError(f"{label} is not a whole number of shares: {value!r}")
    return int(value)


def parse(payload: Any, symbol: str) -> dict[date, Flow]:
    """The days of one answer; OfficialDataError when anything of it is unknown."""

    label = f"FinMind {DATASET} {symbol}"
    if not isinstance(payload, dict) or payload.get("status") != 200:
        raise OfficialDataError(f"{label} is not a success: {str(payload)[:120]}")
    if not isinstance(payload.get("data"), list):
        raise OfficialDataError(f"{label} has no data list")
    days: dict[date, dict[str, tuple[int, int]]] = defaultdict(dict)
    for row in payload["data"]:
        if not isinstance(row, dict) or row.get("stock_id") != symbol:
            raise OfficialDataError(f"{label} has a row of another stock: {row!r:.120}")
        try:
            day = date.fromisoformat(str(row.get("date")))
        except ValueError as exc:
            raise OfficialDataError(f"{label} has a bad date: {row!r:.120}") from exc
        name = row.get("name")
        if not FIRST_DATE <= day <= LAST_DATE:
            raise OfficialDataError(f"{label} reports {day} outside the request")
        if name not in NAMES:
            raise OfficialDataError(f"{label} has an unknown investor {name!r}")
        if name in days[day]:
            raise OfficialDataError(f"{label} reports {day} {name} twice")
        days[day][name] = (
            _count(row.get("buy"), f"{label} {day} {name} buy"),
            _count(row.get("sell"), f"{label} {day} {name} sell"),
        )
    result = {}
    for day, rows in days.items():
        if DEALER_TOTAL & rows.keys() and DEALER_PARTS & rows.keys():
            raise OfficialDataError(f"{label} {day} has a dealer total and its parts")

        def net(names: frozenset[str]) -> int | None:
            found = [rows[name] for name in names if name in rows]
            return sum(buy - sell for buy, sell in found) if found else None

        result[day] = Flow(
            net(FOREIGN),
            net(TRUST),
            net(DEALER_TOTAL | DEALER_PARTS),
            max(max(pair) for pair in rows.values()),
        )
    return result


# --- files -----------------------------------------------------------------


def _write_json(path: Path, value: Any) -> None:
    """Whole or not at all: a stopped run leaves no half file behind."""

    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    with part.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False)
        handle.flush()
        os.fsync(handle.fileno())
    part.replace(path)


def _targets(directory: Path) -> list[str]:
    path = directory / "targets.json"
    if not path.is_file():
        raise Refused(f"{path} is missing: run finmind-insti plan first")
    return json.loads(path.read_text(encoding="utf-8"))["symbols"]


def _raw_path(directory: Path, symbol: str) -> Path:
    return directory / "raw" / f"{symbol}.json"


# --- plan ------------------------------------------------------------------


def plan(db: Session, directory: Path) -> dict[str, Any]:
    found = db.execute(
        select(Instrument.symbol, Instrument.status, Instrument.instrument_type)
        .where(
            Instrument.exchange == EXCHANGE,
            Instrument.instrument_type.in_(("stock", "ipo")),
            select(MarketBar.id)
            .where(
                MarketBar.instrument_id == Instrument.id,
                MarketBar.trading_date >= FIRST_DATE,
                MarketBar.trading_date <= LAST_DATE,
            )
            .exists(),
        )
        .order_by(Instrument.symbol)
    ).all()
    rows = [(symbol, status) for symbol, status, kind in found if kind == "stock"]
    symbols = [symbol for symbol, _status in rows]
    _write_json(directory / "targets.json", {"symbols": symbols})
    return {
        "status": "success",
        "requests": 0,
        "targets": len(symbols),
        "by_status": dict(sorted(Counter(status for _s, status in rows).items())),
        # The studies take stock and ipo; not 0 means the targets miss some of them.
        "ipo_with_bars": len(found) - len(rows),
        "answered": sum(_raw_path(directory, symbol).is_file() for symbol in symbols),
        "example": request_url(symbols[0]) if symbols else None,
    }


# --- fetch -----------------------------------------------------------------


def seconds_to_wait(moment: datetime) -> float:
    """Until the next moment a request may go out; 0 when it may now."""

    start = moment.astimezone(TAIPEI)
    at = start
    while True:
        minute = at.hour * 60 + at.minute
        end = next((b for a, b in QUIET_MINUTES if a <= minute < b), None)
        if end is None:
            past = minute % 120
            if past < EVEN_HOUR_MARGIN:
                end = minute - past + EVEN_HOUR_MARGIN
            elif past >= 120 - EVEN_HOUR_MARGIN:
                end = minute - past + 120 + EVEN_HOUR_MARGIN
        if end is None:
            return (at - start).total_seconds()
        midnight = at.replace(hour=0, minute=0, second=0, microsecond=0)
        at = midnight + timedelta(minutes=end)


def request(url: str) -> Any:
    """One anonymous GET, no retry."""

    import httpx

    try:
        response = httpx.get(url, timeout=60.0)
    except httpx.HTTPError as exc:
        raise OfficialDataError(f"transport failed: {exc!r}") from exc
    if response.status_code in STOP_STATUSES:
        raise RequestStopped(f"HTTP {response.status_code}")
    if response.status_code != 200:
        raise OfficialDataError(f"HTTP {response.status_code}")
    try:
        payload = response.json()
    except ValueError as exc:
        raise OfficialDataError("the answer is not JSON") from exc
    if isinstance(payload, dict) and payload.get("status") in STOP_STATUSES:
        raise RequestStopped(f"status {payload['status']}: {payload.get('msg')}")
    return payload


def fetch(
    directory: Path,
    *,
    max_requests: int | None = None,
    get: Callable[[str], Any] = request,
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    symbols = _targets(directory)
    todo = [s for s in symbols if not _raw_path(directory, s).is_file()]
    asked = todo if max_requests is None else todo[:max_requests]
    failed: list[dict[str, str]] = []
    in_a_row = requests = 0
    stopped = None
    for symbol in asked:
        if requests:
            sleep(REQUEST_INTERVAL_SECONDS)
        wait = seconds_to_wait(now())
        if wait:
            sleep(wait)
        url, at, error = request_url(symbol), now(), None
        requests += 1
        try:
            payload = get(url)
            parse(payload, symbol)
        except OfficialDataError as exc:
            error = str(exc)
            failed.append({"symbol": symbol, "error": error})
            in_a_row += 1
            if isinstance(exc, RequestStopped):
                stopped = f"refused at {symbol}: {error}"
            elif in_a_row >= ABORT_AFTER_FAILURES:
                stopped = f"{in_a_row} failures in a row, last {symbol}"
        else:
            in_a_row = 0
            _write_json(
                _raw_path(directory, symbol),
                {"endpoint": url, "collected_at": at.isoformat(), "payload": payload},
            )
        with (directory / "requests.jsonl").open("a", encoding="utf-8") as log:
            line = {"at": at.isoformat(), "url": url, "error": error}
            log.write(json.dumps(line) + "\n")
        if stopped:
            break
    left = sum(not _raw_path(directory, s).is_file() for s in symbols)
    return {
        "status": "partial" if failed or stopped else "success",
        "requests": requests,
        "targets": len(symbols),
        "left": left,
        "failed": failed,
        "stopped": stopped,
    }


# --- apply -----------------------------------------------------------------


def _run(db: Session, symbol: str) -> IngestionRun:
    key = REQUEST_KEY.format(symbol=symbol)
    run = db.scalar(select(IngestionRun).where(IngestionRun.request_key == key))
    if run is None:
        run = IngestionRun(
            run_type=RUN_TYPE,
            source=DATASET,
            run_date=LAST_DATE,
            status="running",
            request_key=key,
            data_as_of=LAST_DATE.isoformat(),
            metadata_json={},
        )
        db.add(run)
        db.flush()
    return run


def apply(db: Session, directory: Path, *, dry_run: bool = False) -> dict[str, Any]:
    """Write the answers of ``directory``; one commit a stock, so a stopped run resumes."""

    # A dry run may come before init-db adds the table.
    has_table = inspect(db.get_bind()).has_table(
        FinmindInstitutionalDaily.__tablename__
    )
    if not dry_run and not has_table:
        raise Refused(f"{FinmindInstitutionalDaily.__tablename__} is missing: init-db")
    symbols = _targets(directory)
    missing = [s for s in symbols if not _raw_path(directory, s).is_file()]
    if missing and not dry_run:
        raise Refused(f"{len(missing)} stocks have no answer yet: run fetch first")
    total: Counter[str] = Counter()
    years: dict[int, Counter[str]] = defaultdict(Counter)
    empty: list[str] = []
    over_volume: list[dict[str, Any]] = []
    sessions: set[date] = set()
    answered_days: set[date] = set()
    for symbol in symbols:
        if symbol in missing:
            continue
        stored = json.loads(_raw_path(directory, symbol).read_text(encoding="utf-8"))
        flows = parse(stored["payload"], symbol)
        instrument_id = db.scalar(
            select(Instrument.id).where(
                Instrument.exchange == EXCHANGE, Instrument.symbol == symbol
            )
        )
        if instrument_id is None:
            raise Refused(f"{EXCHANGE} {symbol} is not an instrument: run plan again")
        bars = dict(
            db.execute(
                select(MarketBar.trading_date, MarketBar.volume).where(
                    MarketBar.instrument_id == instrument_id,
                    MarketBar.trading_date >= FIRST_DATE,
                    MarketBar.trading_date < OFFICIAL_FIRST_DATE,
                )
            ).all()
        )
        kept = (
            {
                row.trading_date: row
                for row in db.scalars(
                    select(FinmindInstitutionalDaily).where(
                        FinmindInstitutionalDaily.instrument_id == instrument_id
                    )
                )
            }
            if has_table
            else {}
        )
        sessions |= bars.keys()
        # A stock that moved to TWSE has rows on days that are no TPEx day of it.
        answered_days |= flows.keys() & bars.keys()
        if not flows:
            empty.append(symbol)
        total["no_bar_days"] += len(flows.keys() - bars.keys())
        writes: list[tuple[date, dict[str, int | None]]] = []
        with_rows: set[int] = set()
        for day, volume in sorted(bars.items()):
            year = years[day.year]
            year["bar_days"] += 1
            flow = flows.get(day)
            if flow is None:
                year["no_row_days"] += 1
                continue
            if volume is not None and flow.largest > volume:
                year["over_volume"] += 1
                over_volume.append({"symbol": symbol, "date": day.isoformat()})
                continue
            row = kept.get(day)
            values = {name: getattr(flow, name) for name in FIELDS}
            year["rows"] += 1
            with_rows.add(day.year)
            if row is not None and all(
                getattr(row, name) == value for name, value in values.items()
            ):
                year["unchanged"] += 1
                continue
            year["changed"] += 1
            writes.append((day, values))
        for year_number in with_rows:
            years[year_number]["stocks"] += 1
        if dry_run:
            db.expunge_all()
            continue
        if writes:
            run = _run(db, symbol)
            raw = pipeline._upsert_raw_payload(
                db,
                run,
                sources.capture_payload(
                    SOURCE,
                    stored["endpoint"],
                    stored["payload"],
                    LAST_DATE.isoformat(),
                    collected_at=datetime.fromisoformat(stored["collected_at"]),
                ),
            )
            for day, values in writes:
                row = kept.get(day)
                if row is None:
                    row = FinmindInstitutionalDaily(
                        instrument_id=instrument_id, trading_date=day
                    )
                    db.add(row)
                for name, value in values.items():
                    setattr(row, name, value)
                row.available_date = day
                row.source = SOURCE
                row.raw_payload_id = raw.id
                row.collected_at = raw.collected_at
            run.status = "success"
            run.records = len(writes)
            run.finished_at = utcnow()
            run.metadata_json = {"raw_payload_id": raw.id, "changed": len(writes)}
            db.commit()
        db.expunge_all()
    for counts in years.values():
        total.update({k: v for k, v in counts.items() if k != "stocks"})
    return {
        "status": "success",
        "dry_run": dry_run,
        "requests": 0,
        "stocks": len(symbols) - len(missing),
        "without_answer": len(missing),
        "changed": total["changed"],
        "total": dict(sorted(total.items())),
        "years": {y: dict(sorted(c.items())) for y, c in sorted(years.items())},
        "empty_answers": empty,
        "sessions_without_any_row": sorted(
            day.isoformat() for day in sessions - answered_days
        ),
        "over_volume": over_volume[:MAX_LISTED],
    }


# --- worker.cli ------------------------------------------------------------


def _with_db(
    db_path: Path | None, work: Callable[[Session], dict[str, Any]]
) -> dict[str, Any]:
    refused = research_refusal(db_path)
    if refused is not None:
        return {"status": "refused", "error": refused}
    from app.db import SessionLocal

    with SessionLocal() as db:
        try:
            return work(db)
        except Refused as exc:
            db.rollback()
            return {"status": "refused", "error": str(exc)}
        except OfficialDataError as exc:
            db.rollback()
            return {"status": "failed", "error": str(exc)}


def run_plan(directory: str, *, db_path: Path | None = None) -> dict[str, Any]:
    return _with_db(db_path, lambda db: plan(db, Path(directory)))


def run_fetch(directory: str, *, max_requests: int | None = None) -> dict[str, Any]:
    try:
        return fetch(Path(directory), max_requests=max_requests)
    except Refused as exc:
        return {"status": "refused", "error": str(exc)}


def run_apply(
    directory: str, *, dry_run: bool = False, db_path: Path | None = None
) -> dict[str, Any]:
    return _with_db(db_path, lambda db: apply(db, Path(directory), dry_run=dry_run))
