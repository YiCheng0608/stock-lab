"""The home page's shared answers computed ahead, and requests that wait for one another (#1794).

The conditions are the decision's (Issue 1794, comment 7978307682): the same bytes and key as a request, no chasing of
writes, no answer computed twice at once, a failure costs nothing, it can be switched off, it only reads and lets go of
the database, and it leaves no timing line. Rules: docs/spec/api_cache.md 首頁預先算好.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

import app.main as main_module
from app import api, response_cache
from app.api import get_db, router
from app.db import Base, enable_sqlite_concurrent_writes
from app.models import IngestionRun, Instrument
from app.perf_timing import PerfTiming, remove_sql_listeners
from app.response_cache import HOME_SHARED_REQUESTS, HomePrewarm, home_prewarm
from test_plan_tracking import PLAN_DAY, add_bars, sessions_after
from test_plan_tracking import stock as add_stock

ROOT = Path(__file__).resolve().parents[2]
DAYS = sessions_after(PLAN_DAY, 5)
SUMMARY = "/api/home/summary"


@pytest.fixture(autouse=True)
def cache_on(monkeypatch):
    monkeypatch.setenv(response_cache.ENABLED_ENV, "1")
    monkeypatch.setenv("STOCK_GIT_HEAD", "a" * 40)
    monkeypatch.delenv(response_cache.TTL_ENV, raising=False)
    # A test that migrated in this process before ran alembic/env.py's fileConfig, which disables every logger there is.
    monkeypatch.setattr(response_cache.logger, "disabled", False)
    response_cache.CACHE.clear()
    yield
    response_cache.CACHE.clear()


@pytest.fixture
def engine(tmp_path):
    """A database file in WAL mode, as in production: other connections write to it."""
    engine = create_engine(f"sqlite:///{(tmp_path / 'home.db').as_posix()}")
    enable_sqlite_concurrent_writes(engine)
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        instrument = add_stock(db)
        add_bars(db, instrument, [(day, (99.0, 99.5, 98.5, 99.0)) for day in DAYS])
        db.add(
            IngestionRun(
                run_type="collect", source="official", run_date=DAYS[-2], status="success",
                records=1, data_as_of=DAYS[-2].isoformat(),
            )
        )  # fmt: skip
        db.commit()
    yield engine
    engine.dispose()


@pytest.fixture
def app(engine):
    app = FastAPI()
    app.include_router(router)

    def override():
        session = Session(engine, autoflush=False, expire_on_commit=False)
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    return app


class Clock:
    """Stands in for time.monotonic in response_cache, for the entries' age and the prewarm's pauses alike."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    clock = Clock()
    # The module's own name for it: asyncio keeps the real one.
    monkeypatch.setattr(response_cache, "time", SimpleNamespace(monotonic=clock))
    return clock


def _write(engine, number=0):
    with Session(engine) as db:
        db.scalar(select(Instrument)).name = f"改名{number}"
        db.commit()


def _counted(monkeypatch, *, seconds=0.0, fail=()):
    """Counts the summary's computations; each takes SECONDS, and those numbered in FAIL raise."""
    calls = []
    real = api._home_header
    lock = threading.Lock()

    def header(*args, **kwargs):
        with lock:
            calls.append(1)
            number = len(calls)
        time.sleep(seconds)
        if number in fail:
            raise RuntimeError(f"computation {number} failed")
        return real(*args, **kwargs)

    monkeypatch.setattr(api, "_home_header", header)
    return calls


# ---- 1. the same bytes, the same key ----


def test_the_requests_are_the_home_pages_shared_ones():
    body = json.loads((ROOT / "tools/perf/requests.json").read_text(encoding="utf-8"))
    paths = {item["name"]: item["path"] for item in body["requests"]}
    home = [paths[name] for name in body["pages"]["home"]]
    shared = [p for p in home if p.partition("?")[0] in response_cache.SHARED_ROUTES]
    assert sorted(HOME_SHARED_REQUESTS) == sorted(shared)


def test_a_round_leaves_the_bytes_and_the_key_a_request_would(app, engine):
    with TestClient(app) as client:
        asked = {path: client.get(path) for path in HOME_SHARED_REQUESTS}
        keys = set(response_cache.CACHE.keys())
        response_cache.CACHE.clear()
        assert asyncio.run(HomePrewarm(app, engine).round()) is True
        assert set(response_cache.CACHE.keys()) == keys
        for path, first in asked.items():
            assert first.status_code == 200 and first.headers["x-cache"] == "miss"
            ahead = client.get(path)
            assert ahead.headers["x-cache"] == "hit", path
            assert ahead.content == first.content, path
            for name in ("etag", "x-data-date", "x-data-version", "content-type"):
                assert ahead.headers[name] == first.headers[name]


def test_an_answer_computed_ahead_is_not_given_after_a_write(app, engine):
    assert asyncio.run(HomePrewarm(app, engine).round()) is True
    with TestClient(app) as client:
        assert client.get(SUMMARY).headers["x-cache"] == "hit"
        with Session(engine) as db:
            db.add(
                IngestionRun(
                    run_type="collect", source="official", run_date=DAYS[-1], status="success",
                    records=1, data_as_of=DAYS[-1].isoformat(),
                )
            )  # fmt: skip
            db.commit()
        after = client.get(SUMMARY)
        assert after.headers["x-cache"] == "miss"
        assert after.json()["as_of"] == DAYS[-1].isoformat()


# ---- 2. no chasing of writes ----


def _drive(prewarm, clock, seconds, each_step=lambda second: None):
    """Ticks every poll for SECONDS of the clock; returns when the rounds started."""

    async def go():
        rounds = []
        for step in range(int(seconds / response_cache.PREWARM_POLL_SECONDS)):
            each_step(step * response_cache.PREWARM_POLL_SECONDS)
            if await prewarm.tick():
                rounds.append(clock.now)
            clock.now += response_cache.PREWARM_POLL_SECONDS
        return rounds

    return asyncio.run(go())


def test_nothing_is_computed_while_a_daily_keeps_writing(
    app, engine, clock, monkeypatch
):
    calls = _counted(monkeypatch)
    prewarm = HomePrewarm(app, engine)
    # A commit every 4 s for two minutes, as a daily's: less than the settle time apart.
    writing = _drive(
        prewarm, clock, 120, lambda s: _write(engine, s) if s % 4 == 0 else None
    )
    assert writing == [] and calls == []
    stopped = clock.now
    after = _drive(prewarm, clock, 60)
    assert len(after) == 1 and len(calls) == 1
    assert after[0] - stopped <= response_cache.PREWARM_SETTLE_SECONDS


def test_writes_far_enough_apart_still_keep_the_shortest_interval(
    app, engine, clock, monkeypatch
):
    calls = _counted(monkeypatch)
    rounds = _drive(
        HomePrewarm(app, engine),
        clock,
        300,
        lambda s: _write(engine, s) if s % 10 == 0 else None,
    )
    gaps = [later - earlier for earlier, later in zip(rounds, rounds[1:])]
    assert len(rounds) > 2 and min(gaps) >= 30
    assert len(calls) == len(rounds)


def test_with_nothing_written_the_answers_never_run_out(app, engine, clock):
    prewarm = HomePrewarm(app, engine)
    _drive(prewarm, clock, 20)
    ages = []

    def look(_second):
        keys = response_cache.CACHE.keys()
        assert len(keys) == len(HOME_SHARED_REQUESTS)
        ages.append(max(response_cache.CACHE.age(key) for key in keys))

    rounds = _drive(prewarm, clock, 1200, look)
    assert max(ages) < response_cache.DEFAULT_TTL_SECONDS
    assert len(rounds) <= 1200 / (response_cache.DEFAULT_TTL_SECONDS * 0.7) + 1


def test_an_entry_a_request_just_made_is_left_alone_and_lasts_to_the_next_round(
    app, engine, clock, monkeypatch
):
    calls = _counted(monkeypatch)
    with TestClient(app) as client:
        client.get(SUMMARY)
    prewarm = HomePrewarm(app, engine)
    clock.now += 50
    _drive(prewarm, clock, 20)
    assert len(calls) == 1
    key = next(k for k in response_cache.CACHE.keys() if k.startswith(SUMMARY))
    ages = []
    _drive(
        prewarm, clock, 400, lambda _s: ages.append(response_cache.CACHE.age(key) or 0)
    )
    assert max(ages) < response_cache.DEFAULT_TTL_SECONDS and len(calls) == 2


# ---- 3. no answer computed twice at once ----


def _gather(*coroutines):
    async def go():
        return await asyncio.wait_for(
            asyncio.gather(*coroutines, return_exceptions=True), timeout=20
        )

    return asyncio.run(go())


def test_requests_and_the_prewarm_for_the_same_answer_compute_it_once(
    app, engine, monkeypatch
):
    calls = _counted(monkeypatch, seconds=0.3)
    prewarm = HomePrewarm(app, engine)
    assert _gather(*(prewarm._get(SUMMARY) for _ in range(5))) == [200] * 5
    assert len(calls) == 1


def test_a_failed_computation_leaves_the_waiting_requests_to_compute(
    app, engine, monkeypatch
):
    calls = _counted(monkeypatch, seconds=0.3, fail={1})
    prewarm = HomePrewarm(app, engine)
    answers = _gather(*(prewarm._get(SUMMARY) for _ in range(3)))
    assert sum(isinstance(a, RuntimeError) for a in answers) == 1
    assert answers.count(200) == 2
    # The two that waited: one computes, the other joins it or computes too, neither waits for ever.
    assert 2 <= len(calls) <= 3


def test_a_cancelled_waiter_does_not_take_the_others_down(app, engine, monkeypatch):
    calls = _counted(monkeypatch, seconds=0.4)
    prewarm = HomePrewarm(app, engine)

    async def go():
        tasks = [asyncio.create_task(prewarm._get(SUMMARY))]
        while not calls:
            await asyncio.sleep(0.01)
        tasks += [asyncio.create_task(prewarm._get(SUMMARY)) for _ in range(2)]
        await asyncio.sleep(0.2)
        tasks[1].cancel()
        return await asyncio.wait_for(
            asyncio.gather(*tasks, return_exceptions=True), timeout=20
        )

    first, cancelled, third = asyncio.run(go())
    assert (first, third) == (200, 200) and isinstance(
        cancelled, asyncio.CancelledError
    )
    assert len(calls) == 1


def test_a_stuck_computation_does_not_hold_the_others_for_ever(
    app, engine, monkeypatch
):
    calls = []
    release = threading.Event()
    real = api._home_header

    def header(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            release.wait(20)
        return real(*args, **kwargs)

    monkeypatch.setattr(api, "_home_header", header)
    monkeypatch.setattr(response_cache, "FLIGHT_WAIT_SECONDS", 0.2)
    prewarm = HomePrewarm(app, engine)

    async def go():
        first = asyncio.create_task(prewarm._get(SUMMARY))
        try:
            while not calls:
                await asyncio.sleep(0.01)
            second = await asyncio.wait_for(prewarm._get(SUMMARY), timeout=10)
            assert not first.done()
        finally:
            release.set()
        return second, await asyncio.wait_for(first, timeout=10)

    assert asyncio.run(go()) == (200, 200)
    assert len(calls) == 2


# ---- 4. a failure costs nothing ----


def test_a_failed_round_is_one_warning_and_a_later_round_tries_again(
    app, engine, clock, monkeypatch, caplog
):
    calls = _counted(monkeypatch, fail={1})
    caplog.set_level(logging.WARNING, logger="stock_lab.cache")
    rounds = _drive(HomePrewarm(app, engine), clock, 60)
    assert len(rounds) == 2 and len(calls) == 2
    warnings = [r.getMessage() for r in caplog.records if r.name == "stock_lab.cache"]
    assert warnings == [f"home prewarm failed: {SUMMARY}"]
    # The other answers of the failed round were kept, and the second round completed them.
    assert len(response_cache.CACHE.keys()) == len(HOME_SHARED_REQUESTS)


def test_rounds_that_keep_failing_come_further_apart_with_one_traceback(
    app, engine, clock, monkeypatch, caplog
):
    _counted(monkeypatch, fail=range(1, 7))
    caplog.set_level(logging.WARNING, logger="stock_lab.cache")
    prewarm = HomePrewarm(app, engine)
    rounds = _drive(prewarm, clock, 1600)
    gaps = [later - earlier for earlier, later in zip(rounds, rounds[1:])]
    assert gaps[:6] == [30, 60, 120, 240, 480, 600]
    records = [r for r in caplog.records if r.name == "stock_lab.cache"]
    assert [r.exc_info is not None for r in records] == [True] + [False] * 5
    # The seventh worked: back to the shortest interval.
    assert prewarm._pause() == response_cache.PREWARM_MIN_INTERVAL_SECONDS


def test_the_loop_outlives_a_turn_that_raises(app, engine, monkeypatch, caplog):
    monkeypatch.setattr(response_cache, "PREWARM_POLL_SECONDS", 0.01)
    caplog.set_level(logging.WARNING, logger="stock_lab.cache")
    prewarm = HomePrewarm(app, engine)
    turns = []

    async def tick():
        turns.append(1)
        if len(turns) in (1, 2, 4):
            raise RuntimeError("no such luck")
        return False

    monkeypatch.setattr(prewarm, "tick", tick)

    async def go():
        task = asyncio.create_task(prewarm.run())
        while len(turns) < 5:
            await asyncio.sleep(0.01)
        task.cancel()

    asyncio.run(asyncio.wait_for(go(), timeout=10))
    # Turns 1 and 2 are one failure, turn 4 a new one.
    warnings = [r.getMessage() for r in caplog.records]
    assert warnings == ["home prewarm skipped a turn"] * 2


# ---- 5. switched off ----


@pytest.mark.parametrize(
    ("prewarm", "cache", "runs"),
    [
        (None, "1", False),
        ("off", "1", False),
        ("on", "0", False),
        ("on", "1", True),
        ("TRUE", "1", True),
    ],
)
def test_it_runs_only_when_both_switches_are_on(
    app, engine, monkeypatch, prewarm, cache, runs
):
    if prewarm is None:
        monkeypatch.delenv(response_cache.PREWARM_ENV)
    else:
        monkeypatch.setenv(response_cache.PREWARM_ENV, prewarm)
    monkeypatch.setenv(response_cache.ENABLED_ENV, cache)

    async def go():
        async with home_prewarm(app, engine) as task:
            assert (task is not None) is runs
        assert task is None or task.done()

    asyncio.run(go())


def test_an_unknown_value_is_named():
    with pytest.raises(ValueError, match="STOCK_HOME_PREWARM: 'maybe'"):
        response_cache.prewarm_enabled({"STOCK_HOME_PREWARM": "maybe"})


def test_the_cache_switched_off_later_stops_the_rounds(app, engine, clock, monkeypatch):
    monkeypatch.setenv(response_cache.ENABLED_ENV, "0")
    assert _drive(HomePrewarm(app, engine), clock, 60) == []


def test_the_api_starts_and_stops_it(monkeypatch):
    monkeypatch.setattr(main_module, "check_database_readiness", lambda: None)
    monkeypatch.setenv(response_cache.PREWARM_ENV, "on")
    seen = []

    async def run(self):
        seen.append((self.app, self.engine))
        try:
            await asyncio.Event().wait()
        finally:
            seen.append("stopped")

    monkeypatch.setattr(HomePrewarm, "run", run)
    with TestClient(main_module.app) as client:
        assert client.get("/api/health").status_code == 200
    assert seen == [(main_module.app, main_module.engine), "stopped"]


# ---- 6. it only reads, and lets go ----


def test_a_round_writes_nothing_and_holds_no_connection_or_read_open(app, engine):
    stamp = response_cache.write_stamp(engine)
    assert asyncio.run(HomePrewarm(app, engine).round()) is True
    assert response_cache.write_stamp(engine) == stamp
    assert engine.pool.checkedout() == 0
    _write(engine)
    with engine.connect() as connection:
        busy, _log, _done = connection.execute(
            text("PRAGMA wal_checkpoint(TRUNCATE)")
        ).one()
    assert busy == 0


# ---- 7. no timing line ----


def test_a_round_leaves_no_timing_line_but_a_request_does(app, engine):
    lines: list[str] = []
    timed = PerfTiming(app, emit=lines.append)
    try:
        assert asyncio.run(HomePrewarm(timed, engine).round()) is True
        assert lines == []
        assert TestClient(timed).get(SUMMARY).headers["x-cache"] == "hit"
        assert [json.loads(line)["cache"] for line in lines] == [True]
    finally:
        remove_sql_listeners()


def test_a_header_cannot_ask_for_a_refresh(app, clock, monkeypatch):
    calls = _counted(monkeypatch)
    with TestClient(app) as client:
        client.get(SUMMARY)
        clock.now += timedelta(seconds=200).total_seconds()
        name = response_cache.PREWARM_SCOPE_KEY
        assert client.get(SUMMARY, headers={name: "1"}).headers["x-cache"] == "hit"
    assert len(calls) == 1
