"""Read-only helpers for verified official market-session coverage.

The product has two different coverage baselines:

* a bounded backfill manifest, which is an explicit audit of requested
  sessions; and
* an official snapshot, which may be the only evidence available before a
  backfill has ever been run.

This module keeps the latter conservative.  A session is inferred from a
persisted TAIEX bar with valid official provenance, or from a persisted
date-scoped TWSE MI_INDEX payload linked to a successful/partial official run.
An arbitrary weekday, a stock bar by itself, or a wrong-date payload never
becomes a verified TAIEX session.
"""

from __future__ import annotations

import json
import os
import threading
from collections import OrderedDict, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Iterable

from sqlalchemy import func, literal_column, or_, select
from sqlalchemy.engine import Row
from sqlalchemy.orm import Session

from .history_settings import session_basis_start
from .models import IngestionRun, Instrument, MarketBar, RawPayload, ScheduleRun
from .raw_paths import read_raw_bytes
from .decision_market_reads import read_market_date, read_market_source
from worker.sources import parse_twse_taiex_from_all_daily_payload


DAILY_JOB = "daily"
TAIPEI_UTC_OFFSET = timedelta(hours=8)
# The first session of the stock history (#1 6714433517).  The index history
# reaches back further (2023-09-01, Issue #563) so its long moving averages
# exist on this day; a TAIEX row before it only carries index data and is
# never a session denominator for the stocks (_raw_is_date_verified).  A
# research database starts earlier (STOCK_SESSION_BASIS_START, Issue #692);
# unset, this is 2024-09-30.
SESSION_BASIS_START = session_basis_start()
# worker.index_bars.TWSE_SOURCE: the TAIEX rows the monthly report backfill
# writes.  Before SESSION_BASIS_START only that backfill writes TAIEX rows.
INDEX_HISTORY_SOURCE = "twse_index_ohlcv"


def is_index_history(trading_date: date, source: str | None) -> bool:
    """A TAIEX row of the index history before the stock history (Issue #563)."""

    return trading_date < SESSION_BASIS_START and source == INDEX_HISTORY_SOURCE


def collect_states(db: Session, start_date: date, end_date: date) -> dict[date, str]:
    """complete, non_trading (confirmed official no-data) or missing per weekday.

    The one rule for a confirmed closure, read by the daily catch-up, the
    bounded backfill's target and /api/coverage (Issue #479).  A no-data
    answer counts as closed only when it is confirmed: a daily run recorded
    ``non_trading_day`` for that date, or the answer was obtained after that
    Taipei day ended (a later catch-up or backfill).  A single same-day answer
    (``non_trading_unconfirmed`` whose 23:00 check never ran) stays missing,
    so a wrong "no session" is fetched again.  The holiday schedule is not
    read: a typhoon closure is not in it, while the official no-data answer
    covers both.
    """

    rows_by_day, confirmed_days = _collect_rows(db, start_date, end_date)
    states: dict[date, str] = {}
    day = start_date
    while day <= end_date:
        if day.weekday() < 5:
            states[day] = _collect_state(
                db, day, rows_by_day.get(day, []), day in confirmed_days
            )
        day += timedelta(days=1)
    return states


def confirmed_non_trading_dates(
    db: Session, start_date: date, end_date: date
) -> set[date]:
    """The weekdays of the range that are confirmed closures (``collect_states``).

    Only a day with a no-data answer can be one, so the other days' runs are
    never judged (their metadata is never read).
    """

    rows_by_day, confirmed_days = _collect_rows(db, start_date, end_date)
    return {
        day
        for day, rows in rows_by_day.items()
        if day.weekday() < 5
        and any(row.status == "skipped" for row in rows)
        and _collect_state(db, day, rows, day in confirmed_days) == "non_trading"
    }


@dataclass(frozen=True)
class _CollectRow:
    id: int
    status: str
    started_at: datetime | None
    finished_at: datetime | None


def _collect_rows(
    db: Session, start_date: date, end_date: date
) -> tuple[dict[date, list[_CollectRow]], set[date]]:
    # Without metadata_json: a collect run's metadata is large (about 130 MB
    # for the 69 runs of the 93-day window on the production copy).
    rows_by_day: dict[date, list[_CollectRow]] = defaultdict(list)
    for run_id, run_date, status, started_at, finished_at in db.execute(
        select(
            IngestionRun.id,
            IngestionRun.run_date,
            IngestionRun.status,
            IngestionRun.started_at,
            IngestionRun.finished_at,
        ).where(
            IngestionRun.run_type == "collect",
            IngestionRun.run_date >= start_date,
            IngestionRun.run_date <= end_date,
        )
    ).all():
        rows_by_day[run_date].append(
            _CollectRow(run_id, status, started_at, finished_at)
        )
    confirmed_days = set(
        db.scalars(
            select(ScheduleRun.target_date).where(
                ScheduleRun.job == DAILY_JOB,
                ScheduleRun.target_date >= start_date,
                ScheduleRun.target_date <= end_date,
                ScheduleRun.status == "non_trading_day",
            )
        ).all()
    )
    return rows_by_day, confirmed_days


def _collect_state(
    db: Session, day: date, rows: list[_CollectRow], daily_confirmed: bool
) -> str:
    # Same test as collect's idempotency shortcut: a success with a TAIEX row.
    # The metadata is read in Python, only for that day's successful runs:
    # SQLite 3.40 (the image's) refuses json_extract on a row holding NaN.
    success_ids = [row.id for row in rows if row.status == "success"]
    if success_ids and any(
        int((metadata or {}).get("taiex_records", 0) or 0) > 0
        for metadata in db.scalars(
            select(IngestionRun.metadata_json).where(IngestionRun.id.in_(success_ids))
        ).all()
    ):
        return "complete"
    skipped = [row for row in rows if row.status == "skipped"]
    if not skipped:
        return "missing"
    # The end of the Taipei day in naive UTC, like the stored timestamps.
    day_end = (
        datetime(day.year, day.month, day.day) + timedelta(days=1) - TAIPEI_UTC_OFFSET
    )
    if daily_confirmed or any(
        (row.finished_at or row.started_at or datetime.min) >= day_end
        for row in skipped
    ):
        return "non_trading"
    return "missing"


def _as_date(value: object) -> date | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def has_backfill_manifest(db: Session) -> bool:
    """Return whether an official bounded-backfill audit exists.

    A failed/partial run still counts as an audit record: its coverage is
    allowed to be incomplete, but it must not be confused with the absence of
    any bounded baseline.
    """

    return (
        db.scalar(
            select(IngestionRun.id)
            .where(
                IngestionRun.source == "official",
                IngestionRun.run_type == "backfill",
            )
            .limit(1)
        )
        is not None
    )


def _official_run_ids(db: Session) -> set[int]:
    rows = db.scalars(
        select(IngestionRun.id).where(
            IngestionRun.source == "official",
            IngestionRun.status.in_({"success", "partial", "skipped"}),
            # index_bar_backfill (Issue #552) stores only the four monthly
            # index reports; _raw_is_date_verified accepts only MI_5MINS_HIST
            # of them, and has_backfill_manifest reads run_type backfill only.
            IngestionRun.run_type.in_({"collect", "backfill", "index_bar_backfill"}),
        )
    ).all()
    return {int(item) for item in rows}


def _raw_is_date_verified(
    raw: RawPayload | Row,
    *,
    run_ids: set[int],
    trading_date: date,
) -> bool:
    """Check provenance/date metadata before reading a raw payload."""

    if raw.ingestion_run_id not in run_ids:
        return False
    source = (raw.source or "").casefold()
    endpoint = (raw.endpoint or "").casefold()
    if source != "twse":
        return False
    reported = _as_date(raw.data_as_of)
    # Keep in step with RAW_ENDPOINT_MARKERS, the raw query's SQL pre-filter.
    if "mi_5mins_hist" in endpoint:
        # The monthly TAIEX history report a real index bar points at (Issue
        # #552): its data_as_of is the report's latest row, so the row must be
        # of that month and not after it.  worker.index_bars upgrades only a
        # row that already was a session and has the same close.  The rows it
        # inserts before SESSION_BASIS_START (Issue #563) are index history,
        # not sessions of the stock history.
        return (
            trading_date >= SESSION_BASIS_START
            and reported is not None
            and (reported.year, reported.month)
            == (trading_date.year, trading_date.month)
            and trading_date <= reported
        )
    if reported != trading_date:
        return False
    # MI_INDEX is the date-scoped TWSE report that contains the benchmark
    # summary table.  Other TWSE feeds must not be promoted to a TAIEX basis.
    # The endpoints accepted here are RAW_ENDPOINT_MARKERS; a new one goes there too.
    return "mi_index" in endpoint or "taiex" in endpoint


def _fixture_bar_is_explicit_test_data(row: MarketBar) -> bool:
    """Keep existing isolated synthetic fixtures usable without weakening production.

    Unit/integration fixtures deliberately use names such as ``twse_fixture``
    and have no raw file.  They are not accepted by the official snapshot
    path unless their source explicitly advertises that test-only nature.
    """

    return "fixture" in (row.source or "").casefold()


# The substrings of a TWSE endpoint _raw_is_date_verified accepts (casefolded):
# the raw-only query drops other rows in SQL first (#1724). A new endpoint
# accepted there is added here too, or its raw-only sessions are lost.
RAW_ENDPOINT_MARKERS = ("mi_index", "taiex", "mi_5mins_hist")
# The raw columns the checks read; RawPayload rows are not built (#1724).
RAW_COLUMNS = (
    RawPayload.id,
    RawPayload.ingestion_run_id,
    RawPayload.source,
    RawPayload.endpoint,
    RawPayload.payload_path,
    RawPayload.sha256,
    RawPayload.data_as_of,
)
ISO_DATE_GLOB = "[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]"

# The API's per-process copy of the verified sessions (#1724,
# docs/spec/api_cache.md). Only a session whose ``info`` carries
# SESSION_CACHE_OPT_IN uses it (app.api.get_db sets it; workers never do).
SESSION_CACHE_ENV = "STOCK_SESSION_CACHE"
SESSION_CACHE_OPT_IN = "stock_lab_taiex_session_cache"
SESSION_CACHE_MAX_ENGINES = 8
_session_cache: OrderedDict[tuple[int, bool], tuple[tuple, tuple[date, ...]]] = (
    OrderedDict()
)
_session_cache_lock = threading.Lock()
# One reader per (engine, require_provenance) at a time (#1794): the home page's
# requests come together, and each used to read the same list on its own.
_session_readers: OrderedDict[tuple[int, bool], threading.Lock] = OrderedDict()
# How long one waits for that reader before reading for itself: only a stuck read takes this long.
SESSION_READER_WAIT_SECONDS = 20.0


def session_cache_enabled() -> bool:
    return os.environ.get(SESSION_CACHE_ENV, "1").strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
    }


def clear_session_cache() -> None:
    with _session_cache_lock:
        _session_cache.clear()


def _session_reader(key: tuple[int, bool]) -> threading.Lock:
    with _session_cache_lock:
        lock = _session_readers.setdefault(key, threading.Lock())
        _session_readers.move_to_end(key)
        # Dropping a lock someone still holds only costs a second read.
        while len(_session_readers) > SESSION_CACHE_MAX_ENGINES:
            _session_readers.popitem(last=False)
        return lock


def _session_cache_usable(db: Session) -> bool:
    """Opted in, switched on, and nothing of this session's own is uncommitted."""

    if not db.info.get(SESSION_CACHE_OPT_IN) or not session_cache_enabled():
        return False
    if db.new or db.dirty or db.deleted:
        return False
    if db.in_transaction():
        from .response_cache import _WROTE

        if db.connection().info.get(_WROTE):
            return False
    return True


def _cached_sessions(db: Session, require_provenance: bool) -> tuple[date, ...]:
    """Every verified session of the database, read again once anything commits.

    The key is response_cache.write_stamp (the database file and WAL size and
    mtime plus this process's committed writes, #1666), taken before reading:
    pysqlite reads each SELECT at its own snapshot when no write has begun a
    transaction, so a stored list is never older than its stamp.

    Callers that find nothing wait for the one reading (#1794), then look again
    under a stamp of their own; when that read failed or was not kept, the next
    one reads for itself, as does one that waited SESSION_READER_WAIT_SECONDS.
    """

    from .response_cache import install_write_listeners, write_stamp

    install_write_listeners()
    stamp = write_stamp(db.get_bind())
    key = (stamp[0], require_provenance)
    hit = _stored_sessions(key, stamp)
    if hit is not None:
        return hit
    reader = _session_reader(key)
    alone = reader.acquire(timeout=SESSION_READER_WAIT_SECONDS)
    try:
        stamp = write_stamp(db.get_bind())
        hit = _stored_sessions(key, stamp)
        if hit is not None:
            return hit
        return _read_and_store_sessions(db, key, stamp)
    finally:
        if alone:
            reader.release()


def _stored_sessions(key: tuple[int, bool], stamp: tuple) -> tuple[date, ...] | None:
    with _session_cache_lock:
        hit = _session_cache.get(key)
        if hit is None or hit[0] != stamp:
            return None
        _session_cache.move_to_end(key)
        return hit[1]


def _read_and_store_sessions(
    db: Session, key: tuple[int, bool], stamp: tuple
) -> tuple[date, ...]:
    read, complete = _read_verified_sessions(db, None, None, key[1])
    sessions = tuple(read)
    if not complete:
        # A raw file that could not be read or parsed may be there next time
        # (a move, a disk hiccup): answer without it, keep nothing (#1724).
        return sessions
    with _session_cache_lock:
        _session_cache[key] = (stamp, sessions)
        _session_cache.move_to_end(key)
        while len(_session_cache) > SESSION_CACHE_MAX_ENGINES:
            _session_cache.popitem(last=False)
    return sessions


def verified_taiex_sessions(
    db: Session,
    start_date: date | None = None,
    end_date: date | None = None,
    *,
    require_provenance: bool = True,
    limit: int | None = None,
) -> list[date]:
    """Return sorted TAIEX sessions that are safe to use as denominators.

    ``require_provenance=False`` is used by the backfill worker's historical
    fixture-compatible report.  The API and product decision path use the
    conservative default, which accepts only official raw-linked rows (plus
    explicitly named test fixtures) and a date-validated persisted MI_INDEX
    payload when the index row was not normalized into ``market_bars``.

    Whether a day is a session depends on that day's rows only, so the range
    is a slice of every session: an opted-in API session reads the whole list
    once per write stamp (``_cached_sessions``) and slices it (#1724).
    """

    if start_date and end_date and start_date > end_date:
        return []
    if _session_cache_usable(db):
        sessions: Iterable[date] = _cached_sessions(db, require_provenance)
    else:
        sessions, _complete = _read_verified_sessions(
            db, start_date, end_date, require_provenance
        )
    result = [
        day
        for day in sessions
        if (not start_date or day >= start_date) and (not end_date or day <= end_date)
    ]
    if limit is not None and limit >= 0:
        result = result[-limit:]
    return result


def raw_endpoint_may_pass():
    """False only for an endpoint _raw_is_date_verified always rejects.

    It takes ``endpoint.casefold()``; SQLite's lower() folds ASCII only, so an
    endpoint with any character outside printable ASCII is kept for Python.
    """

    endpoint = func.lower(RawPayload.endpoint)
    return or_(
        *(func.instr(endpoint, marker) > 0 for marker in RAW_ENDPOINT_MARKERS),
        RawPayload.endpoint.op("GLOB")("*[^ -~]*"),
    )


def _raw_date_bound(column, operator: str, bound: date):
    """``column`` passes unless it is a well-formed date beyond ``bound``.

    Python takes the date from ``str(value)[:10]`` (``_as_date``); a value whose
    first ten characters are not NNNN-NN-NN is left for it to judge, so SQL
    never drops a row Python would keep.
    """

    head = func.substr(column, 1, 10)
    beyond = head < bound.isoformat() if operator == "<" else head > bound.isoformat()
    return or_(~head.op("GLOB")(ISO_DATE_GLOB), ~beyond)


def _read_verified_sessions(
    db: Session,
    start_date: date | None,
    end_date: date | None,
    require_provenance: bool,
) -> tuple[list[date], bool]:
    """The sorted sessions, and False when a raw-only day's file failed to read or parse."""

    complete = True
    run_ids = _official_run_ids(db) if require_provenance else set()
    query = (
        # Untyped necessary columns avoid unrelated MarketBar DateTime/price
        # processors; the raw's checks read its columns, not a RawPayload.
        select(
            # Labelled apart from the raw's own ``source`` (the checks read it).
            literal_column("market_bars.trading_date").label("bar_date"),
            literal_column("market_bars.source").label("bar_source"),
            *RAW_COLUMNS,
        )
        .select_from(MarketBar)
        .join(Instrument, Instrument.id == MarketBar.instrument_id)
        .outerjoin(RawPayload, RawPayload.id == MarketBar.raw_payload_id)
        .where(
            Instrument.status == "active",
            Instrument.instrument_type == "index",
            Instrument.exchange == "TWSE",
            Instrument.symbol.in_({"TAIEX", "TWII"}),
        )
    )
    if start_date:
        query = query.where(MarketBar.trading_date >= start_date)
    if end_date:
        query = query.where(MarketBar.trading_date <= end_date)
    sessions: set[date] = set()
    for row in db.execute(query).all():
        stored_date, stored_source = row.bar_date, row.bar_source
        trading_date = read_market_date(stored_date)
        if trading_date is None:
            continue
        if is_index_history(trading_date, read_market_source(stored_source)):
            # Index history, in both modes: the backfill report's
            # require_provenance=False reads /api/coverage (Issue #563).
            continue
        if not require_provenance:
            sessions.add(trading_date)
            continue
        source = read_market_source(stored_source)
        if source is not None and "fixture" in source.casefold():
            sessions.add(trading_date)
        elif row.id is not None and _raw_is_date_verified(
            row,
            run_ids=run_ids,
            trading_date=trading_date,
        ):
            sessions.add(trading_date)

    # A prior official collect may have captured MI_INDEX but omitted the
    # TAIEX normalization (as happened for the existing one-day DB).  The raw
    # payload is still safe evidence when its run/source/data date all agree.
    if require_provenance and run_ids:
        # SQL drops only rows the checks below reject: endpoints without any
        # RAW_ENDPOINT_MARKERS and well-formed dates outside the range.
        raw_query = select(*RAW_COLUMNS).where(
            RawPayload.ingestion_run_id.in_(run_ids),
            RawPayload.source == "twse",
            raw_endpoint_may_pass(),
        )
        if start_date:
            raw_query = raw_query.where(
                _raw_date_bound(RawPayload.data_as_of, "<", start_date)
            )
        if end_date:
            raw_query = raw_query.where(
                _raw_date_bound(RawPayload.data_as_of, ">", end_date)
            )
        for raw in db.execute(raw_query).all():
            candidate = _as_date(raw.data_as_of)
            if candidate is None:
                continue
            # Most official databases already persist a date-validated TAIEX
            # MarketBar linked to this raw payload.  Do not re-read and parse
            # the large MI_INDEX file for a date we have already verified;
            # retain the raw-only fallback only for missing normalized rows.
            if candidate in sessions:
                continue
            if start_date and candidate < start_date:
                continue
            if end_date and candidate > end_date:
                continue
            if not _raw_is_date_verified(
                raw,
                run_ids=run_ids,
                trading_date=candidate,
            ):
                continue
            if not raw.payload_path:
                continue
            try:
                payload = json.loads(read_raw_bytes(raw.payload_path).decode("utf-8"))
            except (OSError, UnicodeError, TypeError, ValueError):
                complete = False
                continue
            try:
                parsed = parse_twse_taiex_from_all_daily_payload(
                    payload,
                    requested_date=candidate,
                    data_as_of=raw.data_as_of,
                    payload_sha256=raw.sha256,
                )
            except (TypeError, ValueError, KeyError):
                complete = False
                parsed = []
            if any(item.trading_date == candidate for item in parsed):
                sessions.add(candidate)

    return sorted(sessions), complete


def official_snapshot_status(
    db: Session,
    sessions: Iterable[date],
    *,
    has_manifest: bool,
) -> dict[str, object]:
    """Describe the baseline without collapsing unknown into partial."""

    verified = sorted(set(sessions))
    if not verified:
        return {
            "status": "unknown",
            "kind": "none",
            "source": "none",
            "message": "尚未建立可核實的官方交易日基準",
            "has_backfill_manifest": has_manifest,
        }
    if has_manifest:
        return {
            "status": "manifest",
            "kind": "backfill_manifest",
            "source": "official_taiex_or_manifest",
            "message": "以官方回補稽核基準計算",
            "has_backfill_manifest": True,
        }
    return {
        "status": "snapshot",
        "kind": "official_snapshot",
        "source": "official_taiex_raw_provenance",
        "message": "目前僅有官方快照，尚無回補稽核基準",
        "has_backfill_manifest": False,
    }
