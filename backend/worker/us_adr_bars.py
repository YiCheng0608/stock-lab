"""Daily bars of five Taiwan stocks' US-listed ADRs from FinMind (Issue #1792).

The same dataset, answer checks, request interval, retry and refusals as the US
indexes (``worker.us_index_bars``): FinMind ``USStockPrice``, anonymous, one GET per
ADR.  The rows go to ``us_adr_daily``, apart from ``instruments`` and
``market_bars``: only the AI lists' last challengers read them
(``ai_list_input.with_adr``), no page, strategy, pool or pre-market reading.

- **When**: serve's ``us`` job after the indexes (Taipei Tuesday to Saturday 07:30,
  08:30, 09:30) and the ``adr`` job at 08:11 (Monday to Friday).  On 2026-12-23, the
  one morning measured, two of the five had D − 1 at 07:31 and all five at 08:11; the
  AI lists' cutoff is 08:15.  An ADR whose D − 1 is stored is not asked again.
- **Window**: every request reads the WINDOW_DAYS before D, long enough to reach the
  session before a Lunar New Year closure.  An ADR's corrections and new rows are
  written in one transaction, so its stored rows of the window are all as the latest
  answer gives them and two ``adj_close`` compare.
- **First seen**: ``first_seen_at`` is the capture that first had the row, never
  rewritten; ``collected_at`` moves with a correction.  The first run's older rows
  were not awaited, so an arrival rate counts only a row of the session its run
  expected (``metadata_json.adrs[...].expected``).
- **Volume** is provisional that morning (it is often corrected the next day) and is
  never given to the AI.
- A US holiday and a late row look the same: no row of D − 1 (``not_there``).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from functools import partial
from typing import Any, Callable, Iterable, Iterator

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.clock import utcnow
from app.models import UsAdrDaily

from . import us_index_bars as us
from .sources import OfficialDataError, capture_payload

SOURCE = "finmind"
RUN_TYPE = "us_adr_collect"
CURRENCY = "USD"
WINDOW_DAYS = 30
# The adr job (08:11): no request starts at or after this, Taipei; a request started
# just before it, with its one retry, ends before the 08:15 cutoff.
LAST_REQUEST = time(8, 14)
MORNING_TIMEOUT_SECONDS = 10.0
TOO_LATE = "too_late"
TAIPEI_OFFSET = timedelta(hours=8)


@dataclass(frozen=True)
class Adr:
    """A Taiwan stock and its US-listed ADR."""

    symbol: str
    tw_symbol: str
    tw_exchange: str = "TWSE"

    @property
    def series_id(self) -> str:
        """FinMind's ``data_id``, as ``us_index_bars`` reads it."""

        return self.symbol


ADRS = (
    Adr("TSM", "2330"),
    Adr("UMC", "2303"),
    Adr("ASX", "3711"),
    Adr("CHT", "2412"),
    Adr("IMOS", "8150"),
)
ADR_BY_STOCK = {(adr.tw_exchange, adr.tw_symbol): adr for adr in ADRS}


@dataclass(frozen=True)
class AdrBar:
    trading_date: date
    open: float
    high: float
    low: float
    close: float
    adj_close: float
    volume: int | None


PRICES = ("open", "high", "low", "close", "adj_close")
VALUES = (*PRICES, "volume")


def request_window(session: date) -> tuple[date, date]:
    return session - timedelta(days=WINDOW_DAYS), session - timedelta(days=1)


def parse_bars(payload: Any, adr: Adr, *, start: date, end: date) -> list[AdrBar]:
    """The sessions of one answer by ``us_index_bars.parse_rows``'s checks, each with
    a readable adjusted close; else OfficialDataError."""

    parsed = us.parse_rows(payload, adr, start=start, end=end)
    adjusted = {
        date.fromisoformat(row["date"]): us._price(row.get("Adj_Close"))
        for row in payload["data"]
    }
    bars = []
    for bar in parsed.bars:
        value = adjusted[bar.trading_date]
        if value is None:
            raise OfficialDataError(
                f"FinMind {us.DATASET} {adr.symbol} has an unreadable Adj_Close on "
                f"{bar.trading_date.isoformat()}"
            )
        bars.append(
            AdrBar(
                bar.trading_date,
                bar.open,
                bar.high,
                bar.low,
                bar.close,
                value,
                bar.volume,
            )
        )
    return bars


def latest_stored(db: Session, adr: Adr) -> date | None:
    return db.scalar(
        select(func.max(UsAdrDaily.trading_date)).where(UsAdrDaily.symbol == adr.symbol)
    )


def store_bars(
    db: Session,
    adr: Adr,
    bars: Iterable[AdrBar],
    raw_payload_id: int,
    captured_at: datetime,
) -> dict[str, Any]:
    """Insert ADR's new sessions and take the later values of its stored ones.

    Nothing of an answer captured before the stored rows is taken: it would mix two
    answers' ``adj_close``."""

    counts = {"inserted": 0, "revised": 0, "unchanged": 0}
    result: dict[str, Any] = {"counts": counts, "revisions": []}
    newest = db.scalar(
        select(func.max(UsAdrDaily.collected_at)).where(UsAdrDaily.symbol == adr.symbol)
    )
    if newest is not None and newest > captured_at:
        result["skipped"] = "older_capture"
        return result
    bars = list(bars)
    stored = {
        row.trading_date: row
        for row in db.scalars(
            select(UsAdrDaily).where(
                UsAdrDaily.symbol == adr.symbol,
                UsAdrDaily.trading_date.in_([bar.trading_date for bar in bars]),
            )
        )
    }
    for bar in bars:
        row = stored.get(bar.trading_date)
        if row is None:
            row = UsAdrDaily(
                symbol=adr.symbol,
                trading_date=bar.trading_date,
                currency=CURRENCY,
                source=SOURCE,
                first_seen_at=captured_at,
            )
            db.add(row)
            counts["inserted"] += 1
        elif all(us._same(getattr(row, key), getattr(bar, key)) for key in VALUES):
            counts["unchanged"] += 1
            continue
        else:
            result["revisions"].append(
                {
                    "symbol": adr.symbol,
                    "trading_date": bar.trading_date.isoformat(),
                    "old": {
                        **{key: getattr(row, key) for key in VALUES},
                        "raw_payload_id": row.raw_payload_id,
                        "collected_at": row.collected_at.isoformat(),
                    },
                    "new": {
                        **{key: getattr(bar, key) for key in VALUES},
                        "raw_payload_id": raw_payload_id,
                    },
                }
            )
            counts["revised"] += 1
        for key in VALUES:
            setattr(row, key, getattr(bar, key))
        row.raw_payload_id = raw_payload_id
        row.collected_at = captured_at
    db.flush()
    return result


@dataclass
class _Fetched:
    adr: Adr
    url: str
    asked: bool = False
    captured: Any = None
    bars: list[AdrBar] | None = None
    error: Exception | str | None = None


def _fetch(
    adrs: Iterable[Adr],
    session: date,
    fetch: Callable[[str], Any],
    late: Callable[[], bool],
) -> Iterator[_Fetched]:
    """GET and parse each ADR as the caller takes it, no database access; after a
    refusal (401/402/403) or once LATE, the rest is not asked."""

    start, end = request_window(session)
    stop: str | None = None
    for adr in adrs:
        item = _Fetched(adr, us.request_url(adr, start, end))
        if stop is None and late():
            stop = f"past {LAST_REQUEST:%H:%M}"
        if stop is not None:
            item.error = f"not asked: {stop}"
            yield item
            continue
        item.asked = True
        try:
            payload = fetch(item.url)
        except Exception as exc:
            item.error = exc
            if isinstance(exc, us.FinMindRefused):
                stop = str(exc)
            yield item
            continue
        try:
            item.bars = parse_bars(payload, adr, start=start, end=end)
        except Exception as exc:
            item.error = exc
            if isinstance(exc, us.FinMindRefused):
                stop = str(exc)
        item.captured = capture_payload(
            us.RAW_SOURCE,
            item.url,
            {"dataset": us.DATASET, "data_id": adr.symbol, "answer": payload},
            item.bars[-1].trading_date.isoformat() if item.bars else None,
        )
        yield item


def _error_text(error: Exception | str | None) -> str:
    if isinstance(error, Exception):
        return f"{type(error).__name__}: {error}"
    return str(error or "no answer")


def _write(
    db: Session, run: Any, item: _Fetched, expected: date, upsert_raw: Callable
) -> dict[str, Any]:
    entry: dict[str, Any] = {"expected": expected.isoformat()}
    if item.captured is not None:
        entry["raw_payload_id"] = upsert_raw(db, run, item.captured).id
    if item.bars is None:
        return {**entry, "status": "failed", "error": _error_text(item.error)}
    captured_at = item.captured.collected_at
    entry.update(
        store_bars(db, item.adr, item.bars, entry["raw_payload_id"], captured_at)
    )
    latest = item.bars[-1].trading_date
    return {
        **entry,
        "status": "complete" if latest >= expected else "not_there",
        "latest": latest.isoformat(),
        "captured_at": captured_at.isoformat(),
    }


def _is_late(session: date) -> bool:
    """Whether LAST_REQUEST of Taipei day SESSION has passed on the real clock; a
    simulated or past day has no such time."""

    now = utcnow() + TAIPEI_OFFSET
    return now.date() == session and now.time() >= LAST_REQUEST


def collect_us_adrs(
    db: Session,
    *,
    session: date,
    fetch: Callable[[str], Any] = us.fetch_json,
    force: bool = False,
    trigger: str = "manual",
    skip_reason: str | None = None,
    late: Callable[[], bool] = lambda: False,
) -> dict[str, Any]:
    """The five ADRs to Taipei day SESSION − 1: one ``us_adr_collect`` run.

    Only an ADR without the session SESSION expects (``us.expected_session``) is
    asked, unless FORCE.  ``already_complete`` asks nothing; ``success`` when every
    ADR asked has that session now, ``failed`` when every one failed, else
    ``partial``.  Each ADR is written and committed before the next is asked, so a
    job stopped at its time limit keeps those it has."""

    from app.models import IngestionRun

    from .pipeline import _upsert_raw_payload

    expected = us.expected_session(session)
    run = IngestionRun(
        run_type=RUN_TYPE,
        source=us.RAW_SOURCE,
        run_date=session,
        status="running",
        started_at=utcnow(),
        metadata_json={"dataset": us.DATASET, "force": force, "trigger": trigger},
    )
    db.add(run)
    db.commit()

    def finish(status: str, **details: Any) -> dict[str, Any]:
        run.status = status
        run.records = details.pop("records", 0)
        run.finished_at = utcnow()
        details.setdefault("requests", 0)
        run.metadata_json = {**run.metadata_json, **details}
        db.commit()
        return {
            "status": status,
            "run_id": run.id,
            "session": session.isoformat(),
            "expected": expected.isoformat(),
            **details,
        }

    try:
        if skip_reason is None and late():
            skip_reason = TOO_LATE
        if skip_reason:
            return finish("skipped", skip_reason=skip_reason)
        latest = {adr: latest_stored(db, adr) for adr in ADRS}
        wanted = [
            adr for adr, day in latest.items() if force or day is None or day < expected
        ]
        if not wanted:
            return finish("already_complete")
        db.commit()  # only reads: end the transaction before the HTTP calls
        requests = 0
        adrs: dict[str, dict[str, Any]] = {
            adr.symbol: {"status": "already_complete", "expected": expected.isoformat()}
            for adr in ADRS
            if adr not in wanted
        }
        for item in _fetch(wanted, session, fetch, late):
            requests += item.asked
            try:
                with db.begin_nested():
                    entry = _write(db, run, item, expected, _upsert_raw_payload)
            except Exception as exc:
                entry = {
                    "expected": expected.isoformat(),
                    "status": "failed",
                    "error": _error_text(exc),
                }
            adrs[item.adr.symbol] = entry
            db.commit()  # and no transaction during the next HTTP call
        asked = [adrs[adr.symbol] for adr in wanted]
        states = {entry["status"] for entry in asked}
        status = (
            "success"
            if states == {"complete"}
            else "failed"
            if states == {"failed"}
            else "partial"
        )
        if status == "failed":
            run.error = "; ".join(entry["error"] for entry in asked)[:2000]
        return finish(
            status,
            requests=requests,
            records=sum(
                entry["counts"]["inserted"] + entry["counts"]["revised"]
                for entry in asked
                if "counts" in entry
            ),
            adrs=adrs,
        )
    except Exception as exc:
        db.rollback()
        failed_run = db.get(IngestionRun, run.id)
        if failed_run is not None:
            failed_run.status = "failed"
            failed_run.error = _error_text(exc)
            failed_run.finished_at = utcnow()
            db.commit()
        raise


def run_adr_collect(
    *,
    session: date | None = None,
    force: bool = False,
    trigger: str = "manual",
    skip_reason: str | None = None,
) -> dict[str, Any]:
    """``index-bars adr-collect``: the adr job's run.  A scheduled one asks nothing
    from LAST_REQUEST on and waits MORNING_TIMEOUT_SECONDS for an answer."""

    from app.db import SessionLocal

    from .index_bars import taipei_today

    session = session or taipei_today()
    options: dict[str, Any] = {}
    if trigger == "scheduler":
        options = {
            "fetch": partial(us.fetch_json, timeout_seconds=MORNING_TIMEOUT_SECONDS),
            "late": lambda: _is_late(session),
        }
    with SessionLocal() as db:
        return collect_us_adrs(
            db,
            session=session,
            force=force,
            trigger=trigger,
            skip_reason=skip_reason,
            **options,
        )


def after_indexes(
    indexes: dict[str, Any], *, session: date | None = None, trigger: str = "manual"
) -> dict[str, Any]:
    """The us job's ADR part, after the indexes' result INDEXES.  Never raises: the
    job's exit is the indexes'.  Nothing is asked after a skipped run or one FinMind
    refused."""

    from app.db import SessionLocal

    from .index_bars import taipei_today

    if indexes.get("status") == "skipped":
        return {"status": "skipped", "skip_reason": "indexes_skipped"}
    if any(
        us.FinMindRefused.__name__ in str(entry.get("error"))
        for entry in indexes.get("series", {}).values()
    ):
        return {"status": "skipped", "skip_reason": "finmind_refused"}
    try:
        with SessionLocal() as db:
            return collect_us_adrs(
                db, session=session or taipei_today(), trigger=trigger
            )
    except Exception as exc:
        return {"status": "failed", "error": _error_text(exc)}
