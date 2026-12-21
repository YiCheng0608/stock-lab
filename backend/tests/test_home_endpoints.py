"""The home page's own endpoints and the stored bar count (#1665).

``/api/home/summary`` gives the header line and the market line,
``/api/home/holdings`` the holding-risk alert, each with the values
``/api/dashboard`` gives them; the dashboard keeps every field it had.  The
header's ``market.bars`` comes from the daily's ``market_counts`` step plus
the bars added since, and from a live count without it.
"""

from __future__ import annotations

from datetime import date, datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from app import api
from app.api import get_db, router
from app.market_overview import (
    MARKET_COUNTS_STEP,
    count_market_bars,
    market_bars_count,
)
from app.models import IngestionRun, MarketBar, ScheduleRun, ScheduleRunStep
from test_plan_tracking import PLAN_DAY, add_bars, fresh_session, sessions_after
from test_plan_tracking import signal as add_signal
from test_plan_tracking import stock as add_stock

DAYS = sessions_after(PLAN_DAY, 5)

# Every top-level key of /api/dashboard before #1665, plus the bar count's
# source: an old client reads all of them (AC-4).
DASHBOARD_KEYS = {
    "as_of",
    "mode",
    "scan_scope",
    "scan_scope_label",
    "market",
    "data_quality",
    "market_overview",
    "signal_status_counts",
    "themes",
    "candidates",
    "actions",
    "holding_actions",
    "action_counts",
    "action_tier_source",
    "empty_states",
}
SUMMARY_KEYS = {
    "as_of",
    "mode",
    "scan_scope",
    "scan_scope_label",
    "market",
    "data_quality",
    "market_overview",
    "market_bars_source",
}


@pytest.fixture
def db():
    with fresh_session() as session:
        instrument = add_stock(session)
        add_bars(session, instrument, [(day, (99.0, 99.5, 98.5, 99.0)) for day in DAYS])
        add_signal(session, instrument)
        session.add(
            IngestionRun(
                run_type="collect",
                source="official",
                run_date=DAYS[-1],
                status="success",
                records=1,
                data_as_of=DAYS[-1].isoformat(),
            )
        )
        session.commit()
        yield session


@pytest.fixture
def client(db):
    app = FastAPI()
    app.include_router(router)

    def override():
        yield db

    app.dependency_overrides[get_db] = override
    with TestClient(app) as test_client:
        yield test_client


def _store_count(db, *, status="success", details=None) -> None:
    run = ScheduleRun(job="daily", target_date=DAYS[-1], status="success")
    db.add(run)
    db.flush()
    db.add(
        ScheduleRunStep(
            schedule_run_id=run.id,
            step=MARKET_COUNTS_STEP,
            sequence=24,
            status=status,
            finished_at=datetime(2026, 9, 9, 14, 0),
            details_json=details
            if details is not None
            else {"status": "success", **count_market_bars(db)},
        )
    )
    db.commit()


def _live(db) -> int:
    return db.scalar(select(func.count(MarketBar.id)))


# ---- contract ----


def test_the_dashboard_keeps_every_field(client):
    body = client.get("/api/dashboard").json()
    assert set(body) == DASHBOARD_KEYS | {"market_bars_source"}
    assert set(body["market"]) == {
        "instruments",
        "bars",
        "groups",
        "source",
        "source_label",
    }
    assert set(body["data_quality"]) == {
        "latest_run",
        "latest_run_source",
        "latest_run_date",
        "latest_run_records",
        "data_as_of",
        "error",
        "updated_at",
    }
    assert body["as_of"] == DAYS[-1].isoformat()
    assert body["market"]["bars"] == 1 + len(DAYS)


@pytest.mark.parametrize("stored", [False, True], ids=["live", "precomputed"])
def test_the_summary_is_the_dashboards_header(client, db, stored):
    if stored:
        _store_count(db)
    summary = client.get("/api/home/summary").json()
    dashboard = client.get("/api/dashboard").json()
    assert set(summary) == SUMMARY_KEYS
    assert {key: dashboard[key] for key in SUMMARY_KEYS} == summary
    assert summary["market_bars_source"]["source"] == (
        "precomputed" if stored else "live"
    )


def test_the_summary_reads_neither_tiers_themes_nor_signals(client, monkeypatch):
    def fail(name):
        def run(*args, **kwargs):
            raise AssertionError(f"/home/summary ran {name}")

        return run

    monkeypatch.setattr(api, "read_action_tier_rows", fail("read_action_tier_rows"))
    monkeypatch.setattr(api, "compact_theme_summary", fail("compact_theme_summary"))
    monkeypatch.setattr(api, "product_signal_ids", fail("product_signal_ids"))
    monkeypatch.setattr(api, "build_action_summaries", fail("build_action_summaries"))
    body = client.get("/api/home/summary").json()
    assert body["as_of"] == DAYS[-1].isoformat()


def test_without_a_run_the_summary_says_so(client, db):
    db.execute(delete(IngestionRun))
    db.commit()
    body = client.get("/api/home/summary").json()
    assert body["as_of"] is None and body["mode"] == "no_data"
    assert body["data_quality"]["latest_run"] == "not_started"
    assert client.get("/api/home/holdings").json() == {
        "as_of": None,
        "holding_actions": [],
    }


# ---- the stored bar count ----


def test_without_the_step_the_count_is_live(db):
    assert market_bars_count(db) == (
        _live(db),
        {"source": "live", "reason": "missing", "computed_at": None},
    )


def test_the_stored_count_adds_the_bars_written_since(db):
    _store_count(db)
    stored = _live(db)
    count, source = market_bars_count(db)
    assert count == stored and source["source"] == "precomputed"
    assert source["computed_at"] == "2026-09-09T14:00:00+00:00"
    # A later writer (index-bars, us, night, a manual collect) adds bars.
    instrument = add_stock(db, "9102")
    add_bars(db, instrument, [(day, (10.0, 10.0, 10.0, 10.0)) for day in DAYS])
    db.commit()
    assert market_bars_count(db)[0] == _live(db) == stored + 1 + len(DAYS)
    assert market_bars_count(db)[1]["source"] == "precomputed"


def test_a_deleted_newest_bar_makes_the_count_live(db):
    _store_count(db)
    newest = db.scalar(select(func.max(MarketBar.id)))
    db.execute(delete(MarketBar).where(MarketBar.id == newest))
    db.commit()
    count, source = market_bars_count(db)
    assert count == _live(db)
    assert source["source"] == "live" and source["reason"] == "stale"


@pytest.mark.parametrize(
    "status, details",
    [
        ("failed", None),
        ("success", {"status": "success"}),
        ("success", {"count": "12", "max_id": 3}),
        ("success", {"count": True, "max_id": 3}),
    ],
    ids=["failed_step", "no_count", "text_count", "bool_count"],
)
def test_an_unusable_step_row_is_not_read(db, status, details):
    _store_count(db, status=status, details=details)
    count, source = market_bars_count(db)
    assert count == _live(db) and source["source"] == "live"


def test_the_newest_successful_step_wins(db):
    # An older row with a wrong count: only the newest is read.
    _store_count(db, details={"count": 100, "max_id": 1})
    assert market_bars_count(db)[0] == 100 + _live(db) - 1
    _store_count(db)
    count, source = market_bars_count(db)
    assert count == _live(db) and source["source"] == "precomputed"


def test_the_daily_step_stores_the_count(db, monkeypatch):
    from worker import pipeline, schedule_runs

    class Session:
        def __call__(self):
            return self

        def __enter__(self):
            return db

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(pipeline, "SessionLocal", Session())
    result = schedule_runs._market_counts_step(date(2026, 9, 9))
    newest = db.scalar(select(func.max(MarketBar.id)))
    assert result == {
        "status": "success",
        "records": _live(db),
        "count": _live(db),
        "max_id": newest,
    }
    # Only the workbench's stored flow (#1717) comes after it.
    assert schedule_runs.DAILY_STEPS[-2] == MARKET_COUNTS_STEP
    assert schedule_runs.DAILY_STEPS[-1] == "workbench_flow"
    assert MARKET_COUNTS_STEP in schedule_runs.NON_BLOCKING_STEPS
    assert schedule_runs.STEP_REQUIRES[MARKET_COUNTS_STEP] == ()
