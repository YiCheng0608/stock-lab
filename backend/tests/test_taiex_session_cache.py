"""Verified TAIEX sessions: the SQL pre-filter and the API's per-process copy (#1724).

``reference_sessions`` is verified_taiex_sessions as it was before #1724; every
path of the current function (no cache, the opted-in cache, a session with its
own uncommitted writes) answers as it does, also right after a write.
"""

from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, event, literal_column, select
from sqlalchemy.orm import Session, sessionmaker

import app.api as api_module
from app import coverage
from app.coverage import SESSION_CACHE_OPT_IN, verified_taiex_sessions
from app.db import enable_sqlite_foreign_keys
from app.migrations import upgrade_database
from app.models import IngestionRun, Instrument, MarketBar, RawPayload

D0 = date(2026, 12, 18)
MI_INDEX = "https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX"


@pytest.fixture
def engine(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'sessions.db').as_posix()}")
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    yield engine
    engine.dispose()
    coverage.clear_session_cache()


@pytest.fixture
def make(engine):
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@pytest.fixture(autouse=True)
def raw_files(monkeypatch):
    """A raw-only session: the payload names the day it was asked for."""

    monkeypatch.setattr(
        coverage,
        "read_raw_bytes",
        lambda path: json.dumps({"day": path.rsplit("/", 1)[-1]}).encode(),
    )

    def parse(payload, *, requested_date, data_as_of=None, payload_sha256=None):
        if payload.get("day") == requested_date.isoformat():
            return [SimpleNamespace(trading_date=requested_date)]
        return []

    monkeypatch.setattr(coverage, "parse_twse_taiex_from_all_daily_payload", parse)


def opted_in(make):
    db = make()
    db.info[SESSION_CACHE_OPT_IN] = True
    return db


def taiex(db):
    row = db.scalar(select(Instrument).where(Instrument.symbol == "TAIEX"))
    if row is None:
        row = Instrument(
            market="TW",
            exchange="TWSE",
            symbol="TAIEX",
            name="TAIEX",
            instrument_type="index",
            status="active",
        )
        db.add(row)
        db.flush()
    return row


def run(db, status="success", run_type="collect"):
    row = IngestionRun(run_type=run_type, source="official", run_date=D0, status=status)
    db.add(row)
    db.flush()
    return row


def raw(db, ingestion_run, data_as_of, *, endpoint=MI_INDEX, source="twse", path=True):
    parsed = coverage._as_date(data_as_of)
    day = parsed.isoformat() if parsed else str(data_as_of)
    row = RawPayload(
        ingestion_run_id=ingestion_run.id,
        source=source,
        endpoint=endpoint,
        payload_path=f"twse/{day}" if path else None,
        sha256="a" * 64,
        data_as_of=data_as_of,
    )
    db.add(row)
    db.flush()
    return row


def index_bar(db, day, *, raw_row=None, source="twse"):
    db.add(
        MarketBar(
            instrument_id=taiex(db).id,
            trading_date=day,
            close=20000,
            adj_close=20000,
            source=source,
            raw_payload_id=raw_row.id if raw_row is not None else None,
        )
    )
    db.flush()


def weekdays(start, count):
    days, day = [], start
    while len(days) < count:
        if day.weekday() < 5:
            days.append(day)
        day += timedelta(days=1)
    return days


@pytest.fixture
def history(make):
    """Bar-linked, raw-only and rejected days, with every raw shape the pre-filter meets."""

    with make() as db:
        good = run(db)
        failed = run(db, status="failed")
        days = weekdays(date(2026, 9, 1), 80)
        for day in days[:60]:
            index_bar(db, day, raw_row=raw(db, good, day.isoformat()))
        # Raw-only sessions: data_as_of with a time, plain, upper-case endpoint,
        # an endpoint whose casefold (not lower) matches, a TAIEX endpoint.
        raw(db, good, f"{days[60].isoformat()}T13:30:00")
        raw(db, good, days[61].isoformat())
        raw(db, good, days[62].isoformat(), endpoint=MI_INDEX.upper())
        raw(db, good, days[63].isoformat(), endpoint="/indicesReport/MI_5MINſ_HIST")
        raw(db, good, days[64].isoformat(), endpoint="/indicesReport/TAIEX_HIST")
        # A date in the basic ISO form Python's fromisoformat reads.
        raw(db, good, days[68].isoformat().replace("-", ""))
        # Rejected: a feed that is not MI_INDEX, a failed run, a raw without a
        # file, an unreadable date, a raw of another source.
        raw(db, good, days[65].isoformat(), endpoint="/exchangeReport/STOCK_DAY_ALL")
        raw(db, failed, days[66].isoformat())
        raw(db, good, days[67].isoformat(), path=False)
        raw(db, good, "2026-13-01")
        raw(db, good, days[69].isoformat(), source="tpex")
        # The monthly history report: accepted for a bar of its month up to its
        # data date, not for a bar of the month before (#552).
        monthly = raw(
            db, good, days[72].isoformat(), endpoint="/indicesReport/MI_5MINS_HIST"
        )
        index_bar(db, days[70], raw_row=monthly)
        index_bar(db, days[0] - timedelta(days=40), raw_row=monthly)
        # A bar after the monthly report's data date, and a fixture bar.
        index_bar(db, days[75], raw_row=monthly)
        index_bar(db, days[76], source="twse_fixture")
        # Index history before the stock history is never a session (#563).
        index_bar(db, date(2023, 9, 4), source=coverage.INDEX_HISTORY_SOURCE)
        db.commit()
    return days


RANGES = [
    (None, None, None),
    (None, None, 2),
    (None, None, 0),
    (None, None, 120),
    (date(2026, 10, 1), None, None),
    (None, date(2026, 11, 20), 30),
    (date(2026, 11, 1), date(2026, 12, 31), None),
    (date(2026, 12, 1), date(2026, 11, 1), None),
    (date(2026, 9, 1), date(2026, 9, 1), 5),
]


@pytest.mark.parametrize("require_provenance", [True, False])
@pytest.mark.parametrize("start,end,limit", RANGES)
def test_every_path_answers_as_before(
    make, history, start, end, limit, require_provenance
):
    kwargs = dict(require_provenance=require_provenance, limit=limit)
    with make() as plain, opted_in(make) as cached:
        expected = reference_sessions(plain, start, end, **kwargs)
        assert verified_taiex_sessions(plain, start, end, **kwargs) == expected
        # Twice: the first fills the copy, the second reads it.
        assert verified_taiex_sessions(cached, start, end, **kwargs) == expected
        assert verified_taiex_sessions(cached, start, end, **kwargs) == expected


def test_the_fixture_reaches_every_branch(make, history):
    days = history
    with make() as db:
        sessions = set(reference_sessions(db))
    assert set(days[:60]) <= sessions
    # Raw-only, incl. the casefold-only endpoint and the basic ISO date.
    assert set(days[60:65]) | {days[68]} <= sessions
    assert not {days[65], days[66], days[67], days[69]} & sessions
    assert days[70] in sessions and days[75] not in sessions
    assert days[76] in sessions
    assert date(2023, 9, 4) not in sessions


class Statements:
    """The statements that read the TAIEX bars or the raw payloads."""

    def __init__(self, engine):
        self.seen: list[str] = []
        self.engine = engine
        event.listen(engine, "before_cursor_execute", self.record)

    def record(self, _conn, _cursor, statement, *_args):
        lowered = statement.lower()
        if "from market_bars" in lowered or "from raw_payloads" in lowered:
            self.seen.append(statement)

    def close(self):
        event.remove(self.engine, "before_cursor_execute", self.record)


def test_unchanged_data_is_not_read_again(engine, make, history):
    statements = Statements(engine)
    try:
        with opted_in(make) as db:
            first = verified_taiex_sessions(db, end_date=D0, limit=120)
            assert statements.seen
            statements.seen.clear()
            # Other ranges and limits of the same data, as one page asks them.
            assert verified_taiex_sessions(db, end_date=D0, limit=120) == first
            assert verified_taiex_sessions(db, end_date=history[40], limit=2)
            assert verified_taiex_sessions(
                db, start_date=history[10], end_date=history[40], limit=30
            )
        with opted_in(make) as other_request:
            assert (
                verified_taiex_sessions(other_request, end_date=D0, limit=120) == first
            )
        assert statements.seen == []
    finally:
        statements.close()


def _together(make, count=6):
    """COUNT requests asking for the sessions at the same moment, each on its own session."""
    start = threading.Barrier(count)

    def ask(_index):
        with opted_in(make) as db:
            start.wait()
            return verified_taiex_sessions(db)

    with ThreadPoolExecutor(max_workers=count) as pool:
        return list(pool.map(ask, range(count)))


def test_requests_that_come_together_read_once(make, history, monkeypatch):
    """#1794: the home page's requests share one reading instead of each doing its own."""
    with make() as plain:
        expected = verified_taiex_sessions(plain)
    reads = []
    real = coverage._read_verified_sessions

    def slow(*args):
        reads.append(1)
        time.sleep(0.2)
        return real(*args)

    monkeypatch.setattr(coverage, "_read_verified_sessions", slow)
    assert _together(make) == [expected] * 6
    assert len(reads) == 1


def test_a_failed_reading_leaves_the_others_to_read_for_themselves(
    make, history, monkeypatch
):
    with make() as plain:
        expected = verified_taiex_sessions(plain)
    real = coverage._read_verified_sessions
    reads = []

    def first_fails(*args):
        reads.append(1)
        if len(reads) == 1:
            time.sleep(0.2)
            raise RuntimeError("the first reading failed")
        return real(*args)

    monkeypatch.setattr(coverage, "_read_verified_sessions", first_fails)
    start = threading.Barrier(3)

    def ask(_index):
        with opted_in(make) as db:
            start.wait()
            try:
                return verified_taiex_sessions(db)
            except RuntimeError:
                return "failed"

    with ThreadPoolExecutor(max_workers=3) as pool:
        answers = list(pool.map(ask, range(3)))
    assert answers.count("failed") == 1 and answers.count(expected) == 2
    assert len(reads) == 2


def test_a_stuck_reading_does_not_hold_the_others_for_ever(make, history, monkeypatch):
    with make() as plain:
        expected = verified_taiex_sessions(plain)
    real = coverage._read_verified_sessions
    stuck, release = threading.Event(), threading.Event()

    def first_sticks(*args):
        if not stuck.is_set():
            stuck.set()
            release.wait(20)
        return real(*args)

    monkeypatch.setattr(coverage, "_read_verified_sessions", first_sticks)
    monkeypatch.setattr(coverage, "SESSION_READER_WAIT_SECONDS", 0.2)

    def ask():
        with opted_in(make) as db:
            return verified_taiex_sessions(db)

    with ThreadPoolExecutor(max_workers=2) as pool:
        try:
            first = pool.submit(ask)
            assert stuck.wait(10)
            assert pool.submit(ask).result(timeout=10) == expected
            assert not first.done()
        finally:
            release.set()
        assert first.result(timeout=10) == expected


def test_returned_list_is_the_callers_own(make, history):
    with opted_in(make) as db:
        first = verified_taiex_sessions(db)
        expected = list(first)
        first.clear()
        assert verified_taiex_sessions(db) == expected


@pytest.mark.parametrize("writer", ["same_engine", "other_engine"])
def test_a_new_bar_or_raw_is_read_on_the_next_request(engine, make, history, writer):
    new_bar, raw_only = date(2027, 1, 4), date(2027, 1, 5)
    with opted_in(make) as db:
        before = verified_taiex_sessions(db)
        assert new_bar not in before and raw_only not in before

    # The daily of another process writes the same file; the API's own writes
    # go through this engine.
    write_engine = engine if writer == "same_engine" else create_engine(engine.url)
    try:
        with sessionmaker(bind=write_engine)() as db:
            good = db.scalar(
                select(IngestionRun).where(IngestionRun.status == "success")
            )
            index_bar(db, new_bar, raw_row=raw(db, good, new_bar.isoformat()))
            db.commit()
        with opted_in(make) as db, make() as plain:
            after = verified_taiex_sessions(db)
            assert after == reference_sessions(plain)
            assert after[-1] == new_bar

        with sessionmaker(bind=write_engine)() as db:
            good = db.scalar(
                select(IngestionRun).where(IngestionRun.status == "success")
            )
            raw(db, good, raw_only.isoformat())
            db.commit()
        with opted_in(make) as db, make() as plain:
            after = verified_taiex_sessions(db)
            assert after == reference_sessions(plain)
            assert after[-1] == raw_only
    finally:
        if write_engine is not engine:
            write_engine.dispose()


def test_a_worker_session_reads_its_own_write(make, history):
    """No opt-in (worker.daily, backfill, pipeline): the list is read again every call."""

    with opted_in(make) as api:
        verified_taiex_sessions(api)  # the API's copy is filled
    new_day = date(2027, 1, 4)
    with make() as worker:
        assert SESSION_CACHE_OPT_IN not in worker.info
        verified_taiex_sessions(worker)
        good = worker.scalar(
            select(IngestionRun).where(IngestionRun.status == "success")
        )
        index_bar(worker, new_day, raw_row=raw(worker, good, new_day.isoformat()))
        flushed = verified_taiex_sessions(worker)
        assert flushed == reference_sessions(worker)
        assert flushed[-1] == new_day
        worker.commit()
        assert verified_taiex_sessions(worker) == reference_sessions(worker)


def test_an_opted_in_session_with_its_own_write_reads_again(make, history):
    new_day = date(2027, 1, 4)
    with opted_in(make) as db:
        verified_taiex_sessions(db)
        good = db.scalar(select(IngestionRun).where(IngestionRun.status == "success"))
        index_bar(db, new_day, raw_row=raw(db, good, new_day.isoformat()))
        assert verified_taiex_sessions(db)[-1] == new_day
        db.rollback()
        assert new_day not in verified_taiex_sessions(db)


@pytest.mark.parametrize("failure", ["read", "parse"])
def test_a_raw_file_that_failed_is_not_kept(make, history, monkeypatch, failure):
    """A raw-only day whose file failed is read again next request, not kept missing."""

    raw_only = history[61]
    target = "twse/" + raw_only.isoformat()
    broken = {"on": True}
    read = coverage.read_raw_bytes
    parse = coverage.parse_twse_taiex_from_all_daily_payload

    def flaky_read(path):
        if broken["on"] and failure == "read" and path == target:
            raise OSError("raw file unavailable")
        return read(path)

    def flaky_parse(payload, **kwargs):
        if (
            broken["on"]
            and failure == "parse"
            and payload.get("day") == raw_only.isoformat()
        ):
            raise ValueError("unexpected layout")
        return parse(payload, **kwargs)

    monkeypatch.setattr(coverage, "read_raw_bytes", flaky_read)
    monkeypatch.setattr(
        coverage, "parse_twse_taiex_from_all_daily_payload", flaky_parse
    )
    with opted_in(make) as db:
        assert raw_only not in verified_taiex_sessions(db)
    broken["on"] = False
    with opted_in(make) as db, make() as plain:
        recovered = verified_taiex_sessions(db)
        assert raw_only in recovered
        assert recovered == reference_sessions(plain)


def test_switched_off_reads_every_time(engine, make, history, monkeypatch):
    monkeypatch.setenv(coverage.SESSION_CACHE_ENV, "0")
    statements = Statements(engine)
    try:
        with opted_in(make) as db:
            verified_taiex_sessions(db)
            statements.seen.clear()
            verified_taiex_sessions(db)
        assert statements.seen
    finally:
        statements.close()


def test_the_api_session_opts_in():
    generator = api_module.get_db()
    db = next(generator)
    try:
        assert db.info[SESSION_CACHE_OPT_IN] is True
    finally:
        generator.close()


def test_the_raw_query_drops_only_rejected_endpoints(make, history):
    """The SQL pre-filter keeps every raw the Python checks would accept."""

    with make() as db:
        run_ids = coverage._official_run_ids(db)
        rows = db.scalars(select(RawPayload)).all()
        accepted = {
            row.id
            for row in rows
            if (day := coverage._as_date(row.data_as_of)) is not None
            and coverage._raw_is_date_verified(row, run_ids=run_ids, trading_date=day)
        }
        kept = set(
            db.scalars(select(RawPayload.id).where(coverage.raw_endpoint_may_pass()))
        )
    assert accepted and accepted <= kept
    assert len(kept) < len(rows)


# ---- the reference: verified_taiex_sessions before #1724 ----


def reference_sessions(
    db: Session,
    start_date: date | None = None,
    end_date: date | None = None,
    *,
    require_provenance: bool = True,
    limit: int | None = None,
) -> list[date]:
    """verified_taiex_sessions before #1724, kept verbatim as the reference."""

    if start_date and end_date and start_date > end_date:
        return []
    run_ids = coverage._official_run_ids(db) if require_provenance else set()
    query = (
        # Untyped necessary columns avoid unrelated MarketBar DateTime/price
        # processors. RawPayload and its official file gate remain unchanged.
        select(
            literal_column("market_bars.trading_date"),
            literal_column("market_bars.source"),
            RawPayload,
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
    rows = db.execute(query).all()
    sessions: set[date] = set()
    for stored_date, stored_source, raw in rows:
        trading_date = coverage.read_market_date(stored_date)
        if trading_date is None:
            continue
        if coverage.is_index_history(
            trading_date, coverage.read_market_source(stored_source)
        ):
            # Index history, in both modes: the backfill report's
            # require_provenance=False reads /api/coverage (Issue #563).
            continue
        if not require_provenance:
            sessions.add(trading_date)
            continue
        source = coverage.read_market_source(stored_source)
        if source is not None and "fixture" in source.casefold():
            sessions.add(trading_date)
        elif raw is not None and coverage._raw_is_date_verified(
            raw,
            run_ids=run_ids,
            trading_date=trading_date,
        ):
            sessions.add(trading_date)

    # A prior official collect may have captured MI_INDEX but omitted the
    # TAIEX normalization (as happened for the existing one-day DB).  The raw
    # payload is still safe evidence when its run/source/data date all agree.
    if require_provenance and run_ids:
        raw_query = select(RawPayload).where(
            RawPayload.ingestion_run_id.in_(run_ids),
            RawPayload.source == "twse",
        )
        for raw in db.scalars(raw_query).all():
            candidate = coverage._as_date(raw.data_as_of)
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
            if not coverage._raw_is_date_verified(
                raw,
                run_ids=run_ids,
                trading_date=candidate,
            ):
                continue
            if not raw.payload_path:
                continue
            try:
                payload = json.loads(
                    coverage.read_raw_bytes(raw.payload_path).decode("utf-8")
                )
            except (OSError, UnicodeError, TypeError, ValueError):
                continue
            try:
                parsed = coverage.parse_twse_taiex_from_all_daily_payload(
                    payload,
                    requested_date=candidate,
                    data_as_of=raw.data_as_of,
                    payload_sha256=raw.sha256,
                )
            except (TypeError, ValueError, KeyError):
                parsed = []
            if any(item.trading_date == candidate for item in parsed):
                sessions.add(candidate)

    result = sorted(sessions)
    if limit is not None and limit >= 0:
        result = result[-limit:]
    return result
