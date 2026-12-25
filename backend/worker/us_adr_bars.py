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
- **A row whose values cannot be right** is left out alone (#1888): it is named in the
  run's ``adrs[...].rejected_rows`` and ``warnings``, the other days are written and a
  stored value of that day is kept.  Without a stored value of D − 1 the ADR is then
  ``row_rejected``, not ``not_there``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from functools import partial
from typing import Any, Callable, Iterable, Iterator

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.clock import utcnow
from app.models import IngestionRun, UsAdrDaily

from . import us_index_bars as us
from .sources import capture_payload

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


@dataclass(frozen=True)
class ParsedAdr:
    bars: list[AdrBar]
    # Rows left out (#1888), oldest first.
    rejected: list[us.RejectedRow]
    # The answer's newest row, left out or not.
    last_row_date: date


def parse_bars(payload: Any, adr: Adr, *, start: date, end: date) -> ParsedAdr:
    """The sessions of one answer by ``us_index_bars.parse_rows``'s checks; a row
    without a readable adjusted close is left out too.  OfficialDataError when the
    answer is refused whole or has no usable row."""

    parsed = us.parse_rows(payload, adr, start=start, end=end)
    source = {date.fromisoformat(row["date"]): row for row in payload["data"]}
    rejected = list(parsed.rejected)
    bars = []
    for bar in parsed.bars:
        given = source[bar.trading_date]
        value = us._price(given.get("Adj_Close"))
        if value is None:
            rejected.append(
                us.rejected_row(given, bar.trading_date, "unreadable_adj_close")
            )
            continue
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
    rejected.sort(key=lambda item: item.trading_date)
    if not bars:
        raise us.no_usable_row(f"FinMind {us.DATASET} {adr.symbol}", rejected)
    return ParsedAdr(bars, rejected, parsed.last_row_date)


def rejected_days(
    db: Session, adr: Adr, cutoff_at: datetime, first: date, last: date
) -> set[date]:
    """ADR's weekdays FIRST..LAST whose row was left out (#1888), by the answers
    captured by CUTOFF_AT: of each day the newest answer that covers it decides, so
    a row the source corrected or withdrew is not rejected any more."""

    entries = []
    for run_date, metadata in db.execute(
        select(IngestionRun.run_date, IngestionRun.metadata_json).where(
            IngestionRun.run_type == RUN_TYPE,
            IngestionRun.run_date > first,
        )
    ):
        entry = ((metadata or {}).get("adrs") or {}).get(adr.symbol) or {}
        captured = entry.get("captured_at")
        if captured and datetime.fromisoformat(captured) <= cutoff_at:
            entries.append((datetime.fromisoformat(captured), run_date, entry))
    open_days = {
        day
        for offset in range((last - first).days + 1)
        if (day := first + timedelta(days=offset)).weekday() < 5
    }
    rejected: set[date] = set()
    for _, run_date, entry in sorted(entries, key=lambda item: item[0], reverse=True):
        start = request_window(run_date)[0]
        through = date.fromisoformat(entry.get("last_row_date") or entry["latest"])
        covered = {day for day in open_days if start <= day <= through}
        named = {row["trading_date"] for row in entry.get("rejected_rows") or []}
        rejected |= {day for day in covered if day.isoformat() in named}
        open_days -= covered
    return rejected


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
    parsed: ParsedAdr | None = None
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
            item.parsed = parse_bars(payload, adr, start=start, end=end)
        except Exception as exc:
            item.error = exc
            if isinstance(exc, us.FinMindRefused):
                stop = str(exc)
        item.captured = capture_payload(
            us.RAW_SOURCE,
            item.url,
            {"dataset": us.DATASET, "data_id": adr.symbol, "answer": payload},
            item.parsed.bars[-1].trading_date.isoformat() if item.parsed else None,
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
    if item.parsed is None:
        return {**entry, "status": "failed", "error": _error_text(item.error)}
    parsed, captured_at = item.parsed, item.captured.collected_at
    entry.update(
        store_bars(db, item.adr, parsed.bars, entry["raw_payload_id"], captured_at)
    )
    latest = parsed.bars[-1].trading_date
    status = "complete" if latest >= expected else "not_there"
    if parsed.rejected:
        stored = set(
            db.scalars(
                select(UsAdrDaily.trading_date).where(
                    UsAdrDaily.symbol == item.adr.symbol,
                    UsAdrDaily.trading_date.in_(
                        [row.trading_date for row in parsed.rejected]
                    ),
                )
            )
        )
        entry["rejected_rows"] = us.rejected_entries(parsed.rejected, stored)
        entry["last_row_date"] = parsed.last_row_date.isoformat()
        if expected in {row.trading_date for row in parsed.rejected}:
            status = "complete" if expected in stored else us.ROW_REJECTED
    return {
        **entry,
        "status": status,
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
        warnings = [
            f"us adr bars left out {len(entry['rejected_rows'])} row(s) of {symbol}: "
            + us.rejected_text(entry["rejected_rows"])
            for symbol, entry in adrs.items()
            if entry.get("rejected_rows")
        ]
        return finish(
            status,
            **({"warnings": warnings} if warnings else {}),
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
