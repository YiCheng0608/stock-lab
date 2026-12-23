"""The performance trend (#1668, docs/ops/PERF_TIMING.md 效能趨勢) on an in-memory database and tmp files.

AC-1: the rollup groups by Taipei day and program version, keeps the daily and news runs' times apart from the rest, and a
group below 30 successful lines has no P95 (樣本不足). Also: the version rule, the job's file and row retention, the
admin endpoint (reads only) and the worker command.
"""

from __future__ import annotations

import argparse
import json
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.api as api_module
import app.main as main_module
from app import perf_compare, perf_timing, perf_trend
from app.db import Base, enable_sqlite_foreign_keys
from app.main import app as product_app
from app.models import IngestionRun, PerfRollup, ScheduleRun

DAY = date(2026, 12, 18)  # a Friday; Taipei 00:00 is 2026-12-17 16:00 UTC


@pytest.fixture
def engine():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    enable_sqlite_foreign_keys(engine)
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def session(engine):
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as db:
        yield db


def utc(day: date, hour: int, minute: int = 0, second: int = 0) -> datetime:
    """UTC-naive moment of Taipei DAY HH:MM:SS."""
    start, _ = perf_trend.taipei_day_bounds(day)
    return start + timedelta(hours=hour, minutes=minute, seconds=second)


def line(
    moment: datetime,
    *,
    route="/api/stocks",
    ver="v1",
    total=100.0,
    outcome="ok",
    cache=None,
    method="GET",
    sql=3,
) -> dict:
    return {
        "kind": "api_timing",
        "v": 2,
        "ts": moment.isoformat(timespec="milliseconds") + "+00:00",
        "rid": "0" * 32,
        "method": method,
        "route": route,
        "status": 200 if outcome == "ok" else 500,
        "outcome": outcome,
        "ttfb_ms": total / 2,
        "total_ms": total,
        "sql_count": sql,
        "sql_ms": 1.0,
        "cache": cache,
        "ver": ver,
    }


def write_log(directory, day, records, extra_lines=()):
    directory.mkdir(parents=True, exist_ok=True)
    path = perf_timing.api_log_path(directory, day)
    with path.open("a", encoding="utf-8") as sink:
        for record in records:
            sink.write(json.dumps(record) + "\n")
        for text in extra_lines:
            sink.write(text + "\n")
    return path


def by_key(rows):
    return {(r["version"], r["route"], r["overlap"]): r for r in rows}


# --- AC-1 -------------------------------------------------------------------------------------------------------------


def test_rows_are_grouped_by_taipei_day_and_version(session):
    records = [
        line(utc(DAY, 9), ver="v1", total=10),
        line(utc(DAY, 10), ver="v1", total=20),
        line(utc(DAY, 23, 59), ver="v2", total=30),
        # 00:01 Taipei the next day: not this day's (the file of a day may hold a line past midnight)
        line(utc(DAY + timedelta(days=1), 0, 1), ver="v2", total=999),
        # 23:59 the day before, in UTC terms the same calendar date as DAY's morning
        line(utc(DAY, 0) - timedelta(minutes=1), ver="v1", total=999),
    ]
    rows = perf_trend.rollup_rows(records, [], DAY)
    keyed = by_key(rows)
    assert set(keyed) == {
        ("v1", "/api/stocks", "normal"),
        ("v2", "/api/stocks", "normal"),
    }
    assert keyed[("v1", "/api/stocks", "normal")]["samples"] == 2
    assert keyed[("v1", "/api/stocks", "normal")]["total_median_ms"] == 15.0
    assert keyed[("v2", "/api/stocks", "normal")]["samples"] == 1
    assert all(r["day"] == DAY for r in rows)
    # Two days, two files: each day is its own rows.
    other = perf_trend.rollup_rows(records, [], DAY + timedelta(days=1))
    assert [(r["version"], r["samples"], r["total_median_ms"]) for r in other] == [
        ("v2", 1, 999.0)
    ]


def test_the_daily_and_news_runs_times_are_kept_apart(session):
    session.add(
        ScheduleRun(
            job="daily",
            target_date=DAY,
            trigger="scheduler",
            status="success",
            started_at=utc(DAY, 21, 30),
            finished_at=utc(DAY, 21, 55),
        )
    )
    session.add_all(
        [
            IngestionRun(
                run_type="news",
                source="news",
                run_date=DAY,
                status="success",
                started_at=utc(DAY, 20, 0),
                finished_at=utc(DAY, 20, 5),
            ),
            # news-llm overlapping the daily: the daily wins
            IngestionRun(
                run_type="news_llm",
                source="news_llm",
                run_date=DAY,
                status="success",
                started_at=utc(DAY, 21, 50),
                finished_at=utc(DAY, 22, 10),
            ),
            # another run type is no schedule overlap
            IngestionRun(
                run_type="official_collect",
                source="twse",
                run_date=DAY,
                status="success",
                started_at=utc(DAY, 9, 0),
                finished_at=utc(DAY, 9, 30),
            ),
        ]
    )
    session.flush()
    windows = perf_trend.schedule_windows(session, DAY, utc(DAY + timedelta(days=1), 5))
    records = [
        line(utc(DAY, 9, 10)),  # official_collect only: normal
        line(utc(DAY, 20, 2)),  # news
        line(utc(DAY, 21, 40)),  # daily
        line(utc(DAY, 21, 52)),  # daily and news_llm: daily
        line(utc(DAY, 22, 5)),  # news_llm after the daily: news
        line(utc(DAY, 23, 0)),  # normal
    ]
    keyed = by_key(perf_trend.rollup_rows(records, windows, DAY))
    assert {k[2]: v["samples"] for k, v in keyed.items()} == {
        "normal": 2,
        "news": 2,
        "daily": 2,
    }


def test_a_run_still_going_counts_until_now_and_one_from_the_night_before_reaches_in(
    session,
):
    session.add(
        ScheduleRun(
            job="daily",
            target_date=DAY - timedelta(days=1),
            trigger="scheduler",
            status="running",
            started_at=utc(DAY, 0) - timedelta(minutes=30),
            finished_at=None,
        )
    )
    session.flush()
    windows = perf_trend.schedule_windows(session, DAY, utc(DAY, 0, 20))
    assert perf_trend.overlap_of(utc(DAY, 0, 10), windows) == "daily"
    assert perf_trend.overlap_of(utc(DAY, 0, 30), windows) == "normal"


def test_a_left_over_running_row_counts_only_for_its_jobs_limit(session):
    # a daily and a news killed three days ago never closed their rows
    session.add(
        ScheduleRun(
            job="daily",
            target_date=DAY - timedelta(days=3),
            trigger="scheduler",
            status="running",
            started_at=utc(DAY - timedelta(days=3), 21, 30),
            finished_at=None,
        )
    )
    session.add(
        IngestionRun(
            run_type="news",
            source="news",
            run_date=DAY - timedelta(days=3),
            status="running",
            started_at=utc(DAY - timedelta(days=3), 20, 0),
            finished_at=None,
        )
    )
    session.flush()
    now = utc(DAY + timedelta(days=1), 5, 10)
    windows = perf_trend.schedule_windows(session, DAY, now)
    assert windows == []
    records = [line(utc(DAY, 9, 0)), line(utc(DAY, 21, 40))]
    keyed = by_key(perf_trend.rollup_rows(records, windows, DAY))
    assert {k[2] for k in keyed} == {"normal"}

    # on its own day the rows count until the job's limit, not until now
    windows = perf_trend.schedule_windows(session, DAY - timedelta(days=3), now)
    day3 = DAY - timedelta(days=3)
    assert perf_trend.overlap_of(utc(day3, 23, 59), windows) == "daily"
    assert perf_trend.overlap_of(utc(day3, 21, 20), windows) == "news"
    assert (
        perf_trend.overlap_of(utc(day3 + timedelta(days=1), 0, 1), windows) == "normal"
    )
    later = perf_trend.schedule_windows(session, day3 + timedelta(days=1), now)
    assert [w.kind for w in later] == ["daily"]


def test_the_open_run_limits_are_the_jobs_limits():
    from worker import job

    assert perf_trend.OPEN_RUN_LIMIT == {
        "daily": timedelta(minutes=job.TIME_LIMIT_MINUTES["daily"]),
        "news": timedelta(minutes=job.TIME_LIMIT_MINUTES["news"]),
    }


def test_below_thirty_ok_lines_the_p95_is_insufficient_and_not_computed():
    few = [line(utc(DAY, 9, 0, i), total=float(i + 1)) for i in range(29)]
    # an error and a cancel are counted but are no sample for the percentiles
    few += [line(utc(DAY, 9, 1), outcome="error", total=5000.0)]
    few += [line(utc(DAY, 9, 2), outcome="cancelled", total=6000.0)]
    row = perf_trend.rollup_rows(few, [], DAY)[0]
    assert (row["samples"], row["ok"], row["errors"], row["cancelled"]) == (
        31,
        29,
        1,
        1,
    )
    assert row["total_p95_ms"] is None and row["ttfb_p95_ms"] is None
    assert row["total_median_ms"] == 15.0

    enough = few + [line(utc(DAY, 9, 3), total=30.0)]
    row = perf_trend.rollup_rows(enough, [], DAY)[0]
    assert row["ok"] == 30
    # nearest rank: the 29th smallest of 1..30
    assert row["total_p95_ms"] == 29.0


def test_cache_and_sql_counts():
    records = [
        line(utc(DAY, 9), cache=True, sql=0),
        line(utc(DAY, 10), cache=False, sql=10),
        line(utc(DAY, 11), cache=None, sql=4),
    ]
    row = perf_trend.rollup_rows(records, [], DAY)[0]
    assert (row["cache_known"], row["cache_hits"]) == (2, 1)
    assert row["sql_count_median"] == 4.0


def test_a_version_1_line_without_ver_is_unknown():
    old = line(utc(DAY, 9))
    del old["ver"]
    assert perf_trend.rollup_rows([old], [], DAY)[0]["version"] == "unknown"


# --- the job ----------------------------------------------------------------------------------------------------------


def test_version_2_and_3_lines_of_a_day_are_summed_together():
    """#1794 adds proc_cpu_ms and proc_majflt; the day of the deploy has both kinds of line."""
    old = [line(utc(DAY, 10, i), total=100.0) for i in range(20)]
    new = [
        {**line(utc(DAY, 11, i), total=200.0), "v": 3, "proc_cpu_ms": 9.5, "proc_majflt": 4}
        for i in range(20)
    ]  # fmt: skip
    (row,) = perf_trend.rollup_rows(old + new, [], DAY)
    assert (row["samples"], row["ok"]) == (40, 40)
    assert row["total_median_ms"] == 150.0 and row["total_p95_ms"] == 200.0


def test_a_day_is_replaced_as_a_whole_and_torn_lines_are_skipped(session, tmp_path):
    logs = tmp_path / "perf"
    write_log(
        logs,
        DAY,
        [line(utc(DAY, 9), total=10), line(utc(DAY, 10), total=30)],
        extra_lines=['{"kind":"api_timing","ts":', "uvicorn noise", '{"kind":"other"}'],
    )
    now = utc(DAY + timedelta(days=1), 5, 10)
    assert perf_trend.rollup_day(session, logs, DAY, now) == 1
    assert perf_trend.rollup_day(session, logs, DAY, now) == 1
    rows = session.execute(select(PerfRollup)).scalars().all()
    assert len(rows) == 1 and rows[0].samples == 2 and rows[0].total_median_ms == 20.0


def test_the_job_rolls_up_closed_days_and_prunes_files_and_rows(session, tmp_path):
    logs = tmp_path / "perf"
    today = DAY + timedelta(days=1)
    for day in (DAY - timedelta(days=15), DAY - timedelta(days=1), DAY, today):
        write_log(logs, day, [line(utc(day, 9))])
    session.add(
        PerfRollup(
            day=today - timedelta(days=401),
            version="v0",
            method="GET",
            route="/api/old",
            overlap="normal",
            samples=1,
            ok=1,
            errors=0,
            cancelled=0,
            cache_known=0,
            cache_hits=0,
            computed_at=utc(DAY, 5),
        )
    )
    session.flush()
    result = perf_trend.run_rollup(session, logs, today, utc(today, 5, 10))
    # every closed day still on file (a missed day is caught up), never today
    assert set(result["rolled_up"]) == {
        (DAY - timedelta(days=15)).isoformat(),
        (DAY - timedelta(days=1)).isoformat(),
        DAY.isoformat(),
    }
    assert result["logs_removed"] == [(DAY - timedelta(days=15)).isoformat()]
    assert result["rows_pruned"] == 1
    assert sorted(p.name for p in logs.iterdir()) == [
        f"api-{(DAY - timedelta(days=1)):%Y%m%d}.jsonl",
        f"api-{DAY:%Y%m%d}.jsonl",
        f"api-{today:%Y%m%d}.jsonl",
    ]
    days = (
        session.execute(select(PerfRollup.day).order_by(PerfRollup.day)).scalars().all()
    )
    assert days == [DAY - timedelta(days=15), DAY - timedelta(days=1), DAY]


# --- the version rule -------------------------------------------------------------------------------------------------


def side(p95, ok=30, errors=0, median="p95"):
    """A side whose median is its P95 unless given: the cases below move both together."""
    return {
        "ok": ok,
        "p95": p95,
        "median": p95 if median == "p95" else median,
        "errors": errors,
    }


@pytest.mark.parametrize(
    ("before", "after", "verdict", "reasons"),
    [
        (side(1000), side(1300), "regressed", ["p95"]),  # +30 %, +300 ms
        (side(1000), side(1200), "ok", []),  # exactly 1.20: not above
        (side(100), side(160), "regressed", ["p95"]),  # +60 %, +60 ms
        (side(100), side(150), "ok", []),  # +50 %, but only +50 ms
        (side(3), side(40), "ok", []),  # 13x, but 37 ms: noise of a 304
        (side(100), side(100, errors=1), "regressed", ["errors"]),
        (side(100, errors=2), side(100, errors=2), "ok", []),
        (side(1000), side(2000, errors=1), "regressed", ["p95", "errors"]),
        (side(None, ok=29), side(2000), "insufficient", []),
        (side(100), side(2000, ok=29), "insufficient", []),
        (None, side(2000), "insufficient", []),
        # #1726: the latency reason needs the P95 and the median to cross, not either one
        (
            side(1000, median=500),
            side(1300, median=505),
            "ok",
            [],
        ),  # one outlier moved the P95
        (side(1000, median=500), side(1010, median=700), "ok", []),  # the median alone
        (side(1000, median=500), side(1300, median=700), "regressed", ["p95"]),
        (
            side(1000, median=None),
            side(2000),
            "insufficient",
            [],
        ),  # a side without a median
    ],
)
def test_the_regression_rule(before, after, verdict, reasons):
    assert perf_compare.judge(before, after) == {"verdict": verdict, "reasons": reasons}


def rollup(day, version, p95, ok=30, overlap="normal", route="/api/stocks", errors=0):
    return PerfRollup(
        day=day,
        version=version,
        method="GET",
        route=route,
        overlap=overlap,
        samples=ok + errors,
        ok=ok,
        errors=errors,
        cancelled=0,
        cache_known=0,
        cache_hits=0,
        total_median_ms=p95,
        total_p95_ms=p95 if ok >= 30 else None,
        computed_at=utc(DAY, 5),
    )


def test_the_versions_compare_the_latest_two_on_the_normal_overlap_only():
    rows = [
        rollup(DAY - timedelta(days=5), "v1", 900.0),
        rollup(DAY - timedelta(days=4), "v2", 1000.0),
        rollup(DAY - timedelta(days=3), "v2", 1100.0),  # v2's latest day with a P95
        rollup(
            DAY - timedelta(days=2), "v2", None, ok=5
        ),  # no P95: the day before is used
        rollup(DAY - timedelta(days=1), "v3", 1400.0),
        rollup(DAY - timedelta(days=1), "v3", 5000.0, overlap="daily"),
        rollup(DAY - timedelta(days=1), "v3", 300.0, route="/api/home/summary"),
    ]
    normal = [r for r in rows if r.overlap == "normal"]
    result = perf_trend.version_comparison(normal)
    assert (result["current"], result["previous"]) == ("v3", "v2")
    routes = {r["route"]: r for r in result["routes"]}
    stocks = routes["/api/stocks"]
    assert (
        stocks["previous"]["p95"] == 1100.0
        and stocks["previous"]["day"] == (DAY - timedelta(days=3)).isoformat()
    )
    assert stocks["current"]["p95"] == 1400.0
    assert (
        stocks["current"]["median"] == 1400.0
    )  # the day's total_median_ms, judged with the P95
    assert stocks["verdict"] == "regressed"  # 1400 > 1320 and +300 ms
    assert routes["/api/home/summary"]["verdict"] == "insufficient"  # no v2 side


def test_the_current_version_is_the_one_seen_last_even_a_rollback():
    # deploy day: both versions seen; the one first seen later is the newer, whatever the names sort as
    deploy = [
        rollup(DAY - timedelta(days=2), "v1.2.99", 900.0),
        rollup(DAY - timedelta(days=1), "v1.2.99", 900.0),
        rollup(DAY - timedelta(days=1), "v1.2.100", 950.0),
    ]
    result = perf_trend.version_comparison(deploy)
    assert (result["current"], result["previous"]) == ("v1.2.100", "v1.2.99")
    # rolled back the next day: the older version runs again and is current
    rollback = deploy + [rollup(DAY, "v1.2.99", 900.0)]
    result = perf_trend.version_comparison(rollback)
    assert (result["current"], result["previous"]) == ("v1.2.99", "v1.2.100")


# --- the admin endpoint -----------------------------------------------------------------------------------------------


@pytest.fixture
def client(engine, monkeypatch, tmp_path):
    monkeypatch.setattr(main_module, "check_database_readiness", lambda: None)
    monkeypatch.setattr(perf_timing, "perf_log_dir", lambda: tmp_path / "perf")
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    def override_get_db():
        with factory() as db:
            yield db

    product_app.dependency_overrides[api_module.get_db] = override_get_db
    yield TestClient(product_app), factory
    product_app.dependency_overrides.pop(api_module.get_db, None)


def test_the_endpoint_reads_the_rollups_and_the_check_results_and_writes_nothing(
    client, engine, tmp_path, monkeypatch
):
    http, factory = client
    monkeypatch.setattr(api_module, "utcnow", lambda: utc(DAY, 12))
    with factory() as db:
        db.add_all(
            [
                rollup(DAY - timedelta(days=1), "v1", 900.0),
                rollup(DAY - timedelta(days=1), "v1", None, ok=3, overlap="daily"),
                rollup(DAY - timedelta(days=30), "v0", 800.0),
            ]
        )
        db.commit()
    logs = tmp_path / "perf"
    logs.mkdir()
    (logs / "regress-v2.json").write_text(
        json.dumps(
            {
                "baseline": "v1",
                "candidate": "v2",
                "finished_at": "2026-12-18T02:00:00+00:00",
                "verdict": "regressed",
                "data_date": "2026-12-17",
                "pages": [{"page": "home", "visit": "first", "verdict": "ok"}],
                "requests": [
                    {"name": "stocks-30", "verdict": "regressed"},
                    {"name": "health", "verdict": "ok"},
                ],
            }
        )
    )
    (logs / "regress-broken.json").write_text("{not json")
    writes = []
    event.listen(
        engine,
        "before_cursor_execute",
        lambda _c, _cur, statement, *_a: writes.append(statement)
        if not statement.lstrip().upper().startswith(("SELECT", "PRAGMA"))
        else None,
    )
    response = http.get("/api/system/perf")
    assert response.status_code == 200, response.text
    body = response.json()
    assert writes == []
    assert body["min_samples"] == 30
    assert body["rule"] == {"ratio": 1.2, "min_delta_ms": 50.0, "min_extra_errors": 1,
                            "statistics": ["p95", "median"]}  # fmt: skip
    assert [(r["version"], r["overlap"], r["insufficient"]) for r in body["rows"]] == [
        ("v1", "daily", True),
        ("v1", "normal", False),
    ]
    assert body["versions"]["current"] == "v1" and body["versions"]["previous"] == "v0"
    assert [r["candidate"] for r in body["regress"]] == ["v2"]
    assert body["regress"][0]["requests"] == [
        {"name": "stocks-30", "verdict": "regressed"}
    ]
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(PerfRollup)) == 3


def test_check_results_before_and_after_1699_read_alike(tmp_path):
    """v1.2.134 / v1.2.135 files (no format, order, load) still read, the two new fields null (#1699 AC-3)."""
    old = {
        "baseline": "v1.2.133@4430fc56c461", "candidate": "v1.2.134@b0f26cbabe72",
        "finished_at": "2026-12-20T12:12:00+00:00", "data_date": "2026-12-18", "project": "task-1668",
        "rounds": 30, "verdict": "regressed",
        "rule": {"ratio": 1.2, "min_delta_ms": 50.0, "min_extra_errors": 1, "min_samples": 30},
        "pages": [{"overlap": "no", "visit": "first", "page": "home", "verdict": "ok", "reasons": [],
                   "baseline": {"n": 30, "ok": 30, "p95": 634.2, "median": 600.0, "errors": 0},
                   "candidate": {"n": 30, "ok": 30, "p95": 686.7, "median": 650.0, "errors": 0}}],
        "requests": [{"overlap": "no", "visit": "first", "name": "stock-page", "verdict": "regressed",
                      "reasons": ["p95"], "baseline": None, "candidate": None}],
    }  # fmt: skip
    new = dict(
        old,
        candidate="v1.2.136@cafe00000000",
        finished_at="2026-12-22T12:12:00+00:00",
        format=2,
        order={
            "mode": "sequential",
            "reason": "migration",
            "block_rounds": None,
            "sequence": [],
        },
        load={"wait_limit_min": 30.0, "waited_s": 90.0, "waits": [], "loadavg": []},
    )
    odd = dict(
        old,
        candidate="odd",
        finished_at="2026-12-21T12:12:00+00:00",
        order="x",
        load={"waited_s": True},
    )
    for name, body in (("v1.2.134", old), ("v1.2.136", new), ("odd", odd)):
        (tmp_path / f"regress-{name}.json").write_text(json.dumps(body))
    results = perf_trend.regress_results(tmp_path)
    assert [
        (r["candidate"], r["order_mode"], r["order_reason"], r["load_waited_s"])
        for r in results
    ] == [
        ("v1.2.136@cafe00000000", "sequential", "migration", 90.0),
        ("odd", None, None, None),
        ("v1.2.134@b0f26cbabe72", None, None, None),
    ]
    assert [r["name"] for r in results[-1]["requests"]] == ["stock-page"]
    assert results[-1]["pages"][0]["baseline"]["p95"] == 634.2


def test_the_endpoint_without_rows_or_files(client):
    http, _ = client
    body = http.get("/api/system/perf").json()
    assert body["rows"] == [] and body["regress"] == []
    assert body["versions"] == {"current": None, "previous": None, "routes": []}


# --- the worker command -----------------------------------------------------------------------------------------------


def test_the_worker_rolls_up_and_skips_in_maintenance(
    engine, tmp_path, monkeypatch, capsys
):
    from app import config, db as app_db
    from worker import job, perf_rollup

    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr(app_db, "SessionLocal", factory)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    write_log(tmp_path / "logs" / "perf", DAY, [line(utc(DAY, 9))])
    args = argparse.Namespace(today=DAY + timedelta(days=1), trigger="scheduler")

    monkeypatch.setattr(job, "maintenance_state", lambda _d: {"reason": "test"})
    assert perf_rollup.run(args) == 0
    assert json.loads(capsys.readouterr().out)["reason"] == "maintenance"
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(PerfRollup)) == 0

    # turned on while the rollup ran: read again before the commit, nothing written
    seen = iter([None, {"reason": "deploy"}])
    monkeypatch.setattr(job, "maintenance_state", lambda _d: next(seen))
    assert perf_rollup.run(args) == 0
    assert json.loads(capsys.readouterr().out)["reason"] == "maintenance"
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(PerfRollup)) == 0
    assert "perf-rollup" in job.WRITER_LOCKS

    monkeypatch.setattr(job, "maintenance_state", lambda _d: None)
    assert perf_rollup.run(args) == 0
    said = json.loads(capsys.readouterr().out)
    assert said["status"] == "success" and said["rolled_up"] == {DAY.isoformat(): 1}
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(PerfRollup)) == 1


# --- the migration ----------------------------------------------------------------------------------------------------


def _shape(bind) -> tuple:
    from sqlalchemy import inspect as sa_inspect

    present = sa_inspect(bind)
    columns = sorted(
        (c["name"], str(c["type"]), c["nullable"])
        for c in present.get_columns("perf_rollups")
    )
    uniques = sorted(
        (u["name"], tuple(u["column_names"]))
        for u in present.get_unique_constraints("perf_rollups")
    )
    indexes = sorted(
        (i["name"], tuple(i["column_names"]))
        for i in present.get_indexes("perf_rollups")
    )
    return columns, uniques, indexes


def test_the_migration_goes_down_and_up_to_the_models_table(tmp_path):
    pytest.importorskip("alembic")
    from alembic import command
    from sqlalchemy import inspect as sa_inspect

    from app.migration_revisions import REVISIONS
    from test_commodity_prices import _alembic

    revision = "0081_perf_rollups"
    previous = REVISIONS[REVISIONS.index(revision) - 1]
    migrated = create_engine(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    created = create_engine(f"sqlite:///{(tmp_path / 'c.db').as_posix()}")
    config = _alembic(migrated)
    try:
        command.upgrade(config, revision)
        command.downgrade(config, previous)
        assert not sa_inspect(migrated).has_table("perf_rollups")
        command.upgrade(config, revision)
        Base.metadata.create_all(created, tables=[Base.metadata.tables["perf_rollups"]])
        assert _shape(migrated) == _shape(created)
    finally:
        migrated.dispose()
        created.dispose()
