"""Capital reduction terms of the research database (Issue #1322).

``worker.cli reduction-terms backfill`` gives each ``trading_halts`` row (one
capital reduction stop) its terms in ``capital_reduction_terms``, one to one:
新股 per thousand old shares, cash refunded per share, and the cash dividend
and cash capital increase done together with it.  #1319 chose the sources
(report 7452957149, decision 7453054574):

- **TWSE**: one ``TWTAVUDetail`` request a stop,
  ``?STK_NO=<code>&FILE_DATE=<YYYYMMDD>&response=json`` with the code and date
  of the stop's stored 詳細資料 (``<code>  ,<YYYYMMDD>``).  A stop TWTAUU lists
  in several rows is one ``trading_halts`` row, so it is asked once; two rows
  naming one 詳細資料 share one request.  Each answer is kept as raw
  (``source=twse``).  An answer without a row (``沒有符合條件``, or an empty
  ``data``) is a stop the source does not detail: written with ``listed``
  False and every value NULL.  The answer's 停止買賣日期 must fall in the stop
  (``check_stated_stop``), so another reduction of the code is not taken.
- **TPEx**: the 詳細資料 HTML ``revivt`` already gave (``trading_halts``'s
  ``details_json``): 每壹仟股換發新股票, 每股退還股款, 現金增資總股數,
  現金增資認購價.  0 requests; the row cites the stop's own capture.

A value given as NA, ``-`` or blank, or a field the source does not have, is
NULL, never 0 (TPEx has no cash dividend field).  A value that is not a number,
an answer of another layout (no ``data`` key, TPEx HTML without fields),
another code or stop, or more than one row fails that stop: nothing of it is
written, nothing guessed, and the next run asks again.

Idempotent: a TWSE stop whose stored row was asked with the same 詳細資料 is
not asked again, a rerun writes nothing (all ``unchanged``) and sends no
request.  ``reapply`` rereads the stored TWSE answers (0 requests), also for a
stop without a row (as after 0059 was downgraded and upgraded again): the
latest raw of its endpoint; only a stop never answered is asked.  A TPEx
stop is reread from its ``details_json`` on every run (0 requests).  A stop
whose 詳細資料 changed since (``trading-halts`` rewrote it) is asked again.

Requests: at least ``REQUEST_INTERVAL_SECONDS`` apart on a host, none in the
quiet hours of ``trading_notices.seconds_to_wait`` (Taipei 21:15～23:30 and
ten minutes around the even hours: the run waits), ``ABORT_AFTER_FAILURES``
failed requests in a row stop the run, ``max_requests`` stops it after that
many.  One commit a stop, so a stopped run resumes.  Only on the research
database (``quarterly_xbrl.research_refusal``), holding maintenance mode
(``worker.cli``).
"""

from __future__ import annotations

import html
import re
import sys
import time
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode

from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from app.clock import utcnow
from app.models import CapitalReductionTerm, IngestionRun, Instrument, RawPayload
from app.models import TradingHalt
from worker import pipeline, sources
from worker.quarterly_xbrl import research_refusal
from worker.sources import OfficialDataError
from worker.trading_notices import read_raw, seconds_to_wait

TWSE_DETAIL_ENDPOINT = "https://www.twse.com.tw/rwd/zh/reducation/TWTAVUDetail"
SOURCES = {"TWSE": "twse_twtavudetail", "TPEx": "tpex_revivt"}
HALT_SOURCES = {"TWSE": "twse_twtauu", "TPEx": "tpex_revivt"}
RUN_TYPE = "capital_reduction_terms"
REQUEST_INTERVAL_SECONDS = 3.5
ABORT_AFTER_FAILURES = 5
MAX_LISTED = 200
PROGRESS_EVERY = 25
VALUE_COLUMNS = (
    "new_shares_per_thousand",
    "refund_per_share",
    "cash_dividend_per_share",
    "capital_increase_shares",
    "subscription_price",
)
# The source field of each column (labels without their trailing colon).
TWSE_FIELDS = {
    "new_shares_per_thousand": "每壹仟股換發新股票",
    "refund_per_share": "每股退還股款",
    "cash_dividend_per_share": "原股每股配發現金股利",
    "capital_increase_shares": "減資並(有償)現金增資",
    "subscription_price": "每股認購金額",
}
TWSE_REQUIRED = ("股票代號", "停止買賣日期", "每壹仟股換發新股票", "每股退還股款")
# How long before the stored ``halt_start`` the answer's 停止買賣日期 may be:
# ``trading-halts`` moves or infers halt_start from the bars (a stated date on
# the weekend's Monday after a Saturday halt_start, #1322 review), and two
# reductions of one company are months apart.
STATED_START_SLACK_DAYS = 14
TPEX_FIELDS = {
    "new_shares_per_thousand": "每壹仟股換發新股票",
    "refund_per_share": "每股退還股款",
    "capital_increase_shares": "現金增資總股數",
    "subscription_price": "現金增資認購價",
}
NO_VALUE = frozenset({"", "NA", "N/A", "-", "--"})
_UNITS = re.compile(r"\s*(?:元/股|元|股|%)\s*$")
_NUMBER = re.compile(r"[-+]?\d+(?:\.\d+)?")
_TWSE_DETAIL = re.compile(r"\s*([0-9A-Z]+)\s*,\s*(\d{8})\s*")
_TPEX_PAIR = re.compile(r"<th>(.*?)</th>\s*<td>(.*?)</td>", re.S)
_ROC_DATE = re.compile(r"\s*(\d{2,3})/(\d{1,2})/(\d{1,2})\s*")
_TAG = re.compile(r"<[^>]+>")


class Refused(ValueError):
    """The arguments ask for nothing this may run: nothing is requested."""


# --- values ---------------------------------------------------------------------


def _label(text: Any) -> str:
    return str(text).strip().rstrip("：:").strip()


def _clean(text: Any) -> str:
    value = html.unescape(_TAG.sub(" ", str(text if text is not None else "")))
    return value.replace("&nbsp", " ").replace("\xa0", " ").strip()


def number(text: Any) -> float | None:
    """A source value as a number: NULL for NA, ``-`` or blank; raises otherwise.

    The unit (``股``, ``元/股``) and thousands separators are dropped.
    """

    value = _clean(text).replace(",", "")
    value = _UNITS.sub("", value).strip()
    if value.upper() in NO_VALUE:
        return None
    if not _NUMBER.fullmatch(value):
        raise OfficialDataError(f"value {text!r} is not a number")
    return float(value)


def roc_date(text: Any) -> date:
    """A 民國 date (``105/01/21``); raises when it is not one."""

    match = _ROC_DATE.fullmatch(str(text or ""))
    if not match:
        raise OfficialDataError(f"date {text!r} is not a 民國 date")
    year, month, day = (int(part) for part in match.groups())
    try:
        return date(year + 1911, month, day)
    except ValueError as exc:
        raise OfficialDataError(f"date {text!r} is not a date") from exc


def _values(fields: dict[str, str], names: dict[str, str]) -> dict[str, Any]:
    values: dict[str, Any] = {column: None for column in VALUE_COLUMNS}
    for column, name in names.items():
        if name in fields:
            values[column] = number(fields[name])
    return values


# --- TWSE -------------------------------------------------------------------------


def twse_request(halt: TradingHalt) -> tuple[str, str, str]:
    """(code, YYYYMMDD, endpoint) of the stop's TWTAVUDetail request."""

    detail = (halt.details_json or {}).get("詳細資料")
    match = _TWSE_DETAIL.fullmatch(str(detail or ""))
    if match is None:
        raise OfficialDataError(f"詳細資料 {detail!r} names no code and date")
    code, day = match.groups()
    query = urlencode({"STK_NO": code, "FILE_DATE": day, "response": "json"})
    return code, day, f"{TWSE_DETAIL_ENDPOINT}?{query}"


def parse_twse(payload: Any, code: str) -> tuple[bool, dict[str, Any], dict[str, str]]:
    """(listed, the column values, the row's fields) of a TWTAVUDetail answer."""

    if not isinstance(payload, dict):
        raise OfficialDataError("TWTAVUDetail answer is not an object")
    stat = str(payload.get("stat") or "").strip()
    if stat != "OK":
        if "沒有符合條件" in stat:
            return False, dict.fromkeys(VALUE_COLUMNS), {}
        raise OfficialDataError(f"TWTAVUDetail stat {stat!r}")
    if "data" not in payload:
        raise OfficialDataError("TWTAVUDetail answer has no data")
    rows = payload["data"]
    if rows == []:
        return False, dict.fromkeys(VALUE_COLUMNS), {}
    fields = payload.get("fields")
    if not isinstance(fields, list) or not isinstance(rows, list):
        raise OfficialDataError("TWTAVUDetail answer has no fields or data list")
    names = [_label(name) for name in fields]
    missing = [name for name in TWSE_REQUIRED if name not in names]
    if missing:
        raise OfficialDataError(f"TWTAVUDetail lacks {missing}: {names!r}")
    if len(rows) != 1:
        raise OfficialDataError(f"TWTAVUDetail answered {len(rows)} rows")
    row = rows[0]
    if not isinstance(row, list) or len(row) != len(names):
        raise OfficialDataError(f"TWTAVUDetail row is malformed: {row!r}")
    given = {
        name: "" if value is None else str(value).strip()
        for name, value in zip(names, row)
    }
    if given["股票代號"] != code:
        raise OfficialDataError(
            f"TWTAVUDetail answered code {given['股票代號']!r} for {code}"
        )
    roc_date(given["停止買賣日期"])
    return True, _values(given, TWSE_FIELDS), given


def check_stated_stop(given: dict[str, str], halt: TradingHalt) -> None:
    """Raise unless the answer's 停止買賣日期 falls in ``halt``: from
    ``STATED_START_SLACK_DAYS`` before its ``halt_start`` to the day before its
    resumption.  Another reduction of the same code fails the stop."""

    if not given:  # not listed: no row, no date
        return
    stated = roc_date(given["停止買賣日期"])
    earliest = halt.halt_start - timedelta(days=STATED_START_SLACK_DAYS)
    if not earliest <= stated < halt.resume_date:
        raise OfficialDataError(
            f"TWTAVUDetail answered the stop of {stated} for the stop "
            f"{halt.halt_start}..{halt.resume_date}"
        )


def fetch_official(endpoint: str) -> Any:
    return sources.fetch_json(endpoint)


# --- TPEx -------------------------------------------------------------------------


def parse_tpex(halt: TradingHalt) -> tuple[bool, dict[str, Any], dict[str, str]]:
    """(listed, the column values, the fields) of the stored revivt 詳細資料.

    ``listed`` is False when the HTML has neither 每壹仟股換發新股票 nor
    每股退還股款; a field it lacks is NULL.  HTML without any ``<th>/<td>``
    pair is another layout and fails the stop.
    """

    detail = str((halt.details_json or {}).get("詳細資料") or "")
    fields = {
        _label(_clean(name)): _clean(value)
        for name, value in _TPEX_PAIR.findall(detail)
    }
    if not fields:
        raise OfficialDataError("the revivt 詳細資料 has no <th>/<td> fields")
    listed = any(
        TPEX_FIELDS[column] in fields
        for column in ("new_shares_per_thousand", "refund_per_share")
    )
    return listed, _values(fields, TPEX_FIELDS), fields


# --- writing ----------------------------------------------------------------------


def _write(
    db: Session,
    halt: TradingHalt,
    stored: CapitalReductionTerm | None,
    fields: dict[str, Any],
) -> str:
    """Make the stop's row ``fields``; ``inserted``, ``updated`` or ``unchanged``."""

    if stored is None:
        db.add(CapitalReductionTerm(trading_halt_id=halt.id, **fields))
        return "inserted"
    changed = {
        name: value for name, value in fields.items() if getattr(stored, name) != value
    }
    if not changed:
        return "unchanged"
    for name, value in changed.items():
        setattr(stored, name, value)
    return "updated"


def _row_fields(
    source: str,
    listed: bool,
    values: dict[str, Any],
    given: dict[str, str],
    *,
    endpoint: str,
    data_as_of: str,
    raw: RawPayload,
) -> dict[str, Any]:
    return {
        "source": source,
        "listed": listed,
        **values,
        "endpoint": endpoint,
        "data_as_of": data_as_of,
        "collected_at": raw.collected_at,
        "raw_payload_id": raw.id,
        "details_json": given,
    }


def _kept_answer(
    db: Session, row: CapitalReductionTerm | None, endpoint: str
) -> RawPayload | None:
    """The stored TWTAVUDetail answer ``reapply`` rereads: the row's own, or
    (no row, as after a downgrade dropped the table) the latest raw of the
    endpoint; None sends the request."""

    if row is not None:
        raw = db.get(RawPayload, row.raw_payload_id)
        if raw is None:
            raise OfficialDataError("the stored row has no raw payload")
        return raw
    return db.scalar(
        select(RawPayload)
        .where(RawPayload.source == "twse", RawPayload.endpoint == endpoint)
        .order_by(RawPayload.id.desc())
        .limit(1)
    )


def _empty_counts() -> dict[str, Any]:
    return {
        "halts": 0,
        "inserted": 0,
        "updated": 0,
        "unchanged": 0,
        "failed": 0,
        "not_listed": 0,
        "nulls": Counter(),
    }


def _progress(done: int, total: int, requests: int, started: float) -> None:
    print(
        f'{{"done": {done}, "of": {total}, "requests": {requests}, '
        f'"seconds": {round(time.monotonic() - started, 1)}}}',
        file=sys.stderr,
        flush=True,
    )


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
    if start is not None and end is not None and end < start:
        raise Refused(f"--end {end} is before --start {start}")
    if max_requests is not None and max_requests < 0:
        raise Refused("--max-requests is negative")
    for table in ("trading_halts", "capital_reduction_terms"):
        if not inspect(db.get_bind()).has_table(table):
            raise ValueError(f"{table} is missing: run init-db first")
    started = time.monotonic()
    query = (
        select(TradingHalt, Instrument.symbol)
        .join(Instrument, Instrument.id == TradingHalt.instrument_id)
        .where(TradingHalt.source.in_(tuple(HALT_SOURCES.values())))
        .order_by(TradingHalt.resume_date, TradingHalt.id)
    )
    if start is not None:
        query = query.where(TradingHalt.resume_date >= start)
    if end is not None:
        query = query.where(TradingHalt.resume_date <= end)
    halts = list(db.execute(query).all())
    stored = {
        row.trading_halt_id: row
        for row in db.scalars(
            select(CapitalReductionTerm).where(
                CapitalReductionTerm.trading_halt_id.in_([h.id for h, _ in halts])
            )
        )
    }
    run = IngestionRun(
        run_type=RUN_TYPE,
        source="official",
        run_date=now().date(),
        status="running",
        records=0,
        started_at=utcnow(),
        metadata_json={},
    )
    db.add(run)
    db.commit()
    result = {exchange: _empty_counts() for exchange in SOURCES}
    failed_halts: list[dict[str, Any]] = []
    not_listed: list[dict[str, Any]] = []
    # One request an endpoint within the run: (listed, values, given, raw).
    answers: dict[str, tuple[bool, dict[str, Any], dict[str, str], RawPayload]] = {}
    requests = 0
    failures_in_a_row = 0
    stopped: str | None = None
    for done, (halt, symbol) in enumerate(halts, 1):
        counts = result[halt.exchange]
        counts["halts"] += 1
        row = stored.get(halt.id)
        label = {
            "trading_halt_id": halt.id,
            "exchange": halt.exchange,
            "symbol": symbol,
            "resume_date": halt.resume_date.isoformat(),
        }
        try:
            if halt.exchange == "TPEx":
                raw = db.get(RawPayload, halt.raw_payload_id)
                if raw is None:
                    raise OfficialDataError("the stop has no raw payload")
                listed, values, given = parse_tpex(halt)
                fields = _row_fields(
                    SOURCES["TPEx"],
                    listed,
                    values,
                    given,
                    endpoint=halt.endpoint,
                    data_as_of=halt.data_as_of,
                    raw=raw,
                )
            else:
                code, day, endpoint = twse_request(halt)
                data_as_of = date(int(day[:4]), int(day[4:6]), int(day[6:])).isoformat()
                asked_before = row is not None and row.endpoint == endpoint
                if asked_before and not reapply:
                    counts["unchanged"] += 1
                    _count_nulls(counts, row, not_listed, label)
                    continue
                kept = None
                if endpoint not in answers and reapply:
                    kept = _kept_answer(db, row if asked_before else None, endpoint)
                if endpoint in answers:
                    listed, values, given, raw = answers[endpoint]
                elif kept is not None:
                    raw = kept
                    listed, values, given = parse_twse(read_raw(raw), code)
                    answers[endpoint] = (listed, values, given, raw)
                else:
                    if max_requests is not None and requests >= max_requests:
                        stopped = f"--max-requests {max_requests} reached"
                        break
                    wait = seconds_to_wait(now())
                    if wait > 0:
                        sleep(wait)
                    requests += 1
                    try:
                        payload = fetch(endpoint)
                    except Exception as exc:  # the source's failure, never a crash
                        failures_in_a_row += 1
                        raise OfficialDataError(f"request failed: {exc}") from exc
                    failures_in_a_row = 0
                    if requests % PROGRESS_EVERY == 0:
                        _progress(done, len(halts), requests, started)
                    captured = sources.capture_payload(
                        "twse", endpoint, payload, data_as_of
                    )
                    raw = pipeline._upsert_raw_payload(db, run, captured)
                    db.commit()
                    listed, values, given = parse_twse(payload, code)
                    answers[endpoint] = (listed, values, given, raw)
                check_stated_stop(given, halt)
                fields = _row_fields(
                    SOURCES["TWSE"],
                    listed,
                    values,
                    given,
                    endpoint=endpoint,
                    data_as_of=data_as_of,
                    raw=raw,
                )
        except OfficialDataError as exc:
            db.rollback()
            counts["failed"] += 1
            if len(failed_halts) < MAX_LISTED:
                failed_halts.append({**label, "error": str(exc)})
            if failures_in_a_row >= ABORT_AFTER_FAILURES:
                stopped = f"{failures_in_a_row} failed requests in a row"
                break
            continue
        counts[_write(db, halt, row, fields)] += 1
        db.commit()
        _count_nulls(counts, fields, not_listed, label)
    for counts in result.values():
        counts["changed"] = counts["inserted"] + counts["updated"]
        counts["nulls"] = dict(sorted(counts["nulls"].items()))
    written = sum(counts["changed"] for counts in result.values())
    failed = sum(counts["failed"] for counts in result.values())
    remaining = len(halts) - sum(
        counts["inserted"] + counts["updated"] + counts["unchanged"]
        for counts in result.values()
    )
    status = "partial" if failed or stopped or remaining else "success"
    outcome = {
        "status": status,
        "run_id": run.id,
        "range": [
            start.isoformat() if start else None,
            end.isoformat() if end else None,
        ],
        "halts": len(halts),
        "requests": requests,
        "stopped": stopped,
        "remaining": remaining,
        "changed": written,
        "exchanges": result,
        "failed_halts": failed_halts,
        "not_listed": not_listed[:MAX_LISTED],
        "duration_seconds": round(time.monotonic() - started, 1),
    }
    run = db.get(IngestionRun, run.id)
    run.status = status
    run.records = written
    run.finished_at = utcnow()
    run.error = "; ".join(
        f"{item['symbol']}: {item['error']}" for item in failed_halts
    )[:2000] or (stopped or None)
    run.metadata_json = {
        key: value
        for key, value in outcome.items()
        if key not in {"status", "run_id", "not_listed"}
    }
    db.commit()
    return outcome


def _count_nulls(
    counts: dict[str, Any],
    row: CapitalReductionTerm | dict[str, Any],
    not_listed: list[dict[str, Any]],
    label: dict[str, Any],
) -> None:
    get = row.get if isinstance(row, dict) else lambda name: getattr(row, name)
    if not get("listed"):
        counts["not_listed"] += 1
        not_listed.append(label)
    for column in VALUE_COLUMNS:
        if get(column) is None:
            counts["nulls"][column] += 1


def run_reduction_terms_backfill(
    start: str | None = None,
    end: str | None = None,
    *,
    reapply: bool = False,
    max_requests: int | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """``worker.cli reduction-terms backfill``: refused (exit 2) off the research DB."""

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
                return {"status": "refused", "error": str(exc)}
            except ValueError as exc:
                db.rollback()
                return {"status": "failed", "error": str(exc)}
    finally:
        sources.set_minimum_host_interval(previous)
