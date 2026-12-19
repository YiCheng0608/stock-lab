"""Per-request API timing (#1662, docs/ops/PERF_TIMING.md), on an in-memory database.

The product app (``app.main:app``) is driven through ``TestClient`` wrapped in ``PerfTiming`` with the lines collected in a
list: every field is there, the route is the template and not the path, the SQL count equals what the engine itself saw,
and no holding, symbol, query value or note reaches a line. ``app.main`` wires the middleware only when
``STOCK_PERF_TIMING`` is on (checked in a child interpreter, so this process's app is not rebuilt).
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.api as api_module
import app.main as main_module
from app import config, perf_timing
from app.db import Base, enable_sqlite_foreign_keys
from app.main import app as product_app
from app.models import Instrument, PortfolioPosition
from app.perf_timing import PerfTiming

FIELDS = {
    "kind",
    "v",
    "ts",
    "rid",
    "method",
    "route",
    "status",
    "outcome",
    "ttfb_ms",
    "total_ms",
    "sql_count",
    "sql_ms",
    "cache",
}
PRIVATE = ("PRIV7", "私房股", "4321", "98.76", "secret-note", "2026-09-04", "q=")
BACKEND = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def skip_readiness(monkeypatch):
    monkeypatch.setattr(main_module, "check_database_readiness", lambda: None)


@pytest.fixture
def memory_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    enable_sqlite_foreign_keys(engine)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    def override_get_db():
        with factory() as db:
            yield db

    product_app.dependency_overrides[api_module.get_db] = override_get_db
    with factory() as db:
        instrument = Instrument(
            market="TW",
            exchange="TWSE",
            symbol="PRIV7",
            name="私房股",
            instrument_type="stock",
            status="active",
        )
        db.add(instrument)
        db.flush()
        db.add(
            PortfolioPosition(
                instrument_id=instrument.id,
                shares=4321,
                average_cost=98.76,
                note="secret-note",
            )
        )
        db.commit()
    yield engine
    product_app.dependency_overrides.pop(api_module.get_db, None)
    engine.dispose()
    perf_timing.remove_sql_listeners()


@pytest.fixture
def timed():
    lines: list[str] = []
    client = TestClient(PerfTiming(product_app, emit=lines.append))
    yield client, lines
    perf_timing.remove_sql_listeners()


def _one(lines):
    assert len(lines) == 1, lines
    record = json.loads(lines[0])
    assert set(record) == FIELDS
    return record


def _count_statements(engine):
    seen = []
    event.listen(engine, "before_cursor_execute", lambda *a: seen.append(1))
    return seen


def test_stock_page_line_has_every_field_and_the_route_template(memory_db, timed):
    client, lines = timed
    seen = _count_statements(memory_db)
    response = client.get("/api/stocks/TWSE/PRIV7", params={"as_of": "2026-09-04"})
    record = _one(lines)
    assert record["kind"] == "api_timing" and record["v"] == 1
    assert record["method"] == "GET"
    assert record["route"] == "/api/stocks/{exchange}/{symbol}"
    assert record["status"] == response.status_code
    assert record["outcome"] == ("ok" if response.status_code < 500 else "error")
    assert record["sql_count"] == len(seen) > 0
    assert 0 <= record["sql_ms"] <= record["total_ms"]
    assert 0 <= record["ttfb_ms"] <= record["total_ms"]
    assert record["cache"] is None
    assert re.fullmatch(r"[0-9a-f]{32}", record["rid"])
    assert response.headers["x-request-id"] == record["rid"]
    for value in PRIVATE:
        assert value not in lines[0]


def test_portfolio_line_holds_no_holding_or_query_value(memory_db, timed):
    client, lines = timed
    seen = _count_statements(memory_db)
    response = client.get("/api/portfolio", params={"q": "PRIV7"})
    assert response.status_code == 200
    body = response.text
    assert (
        "PRIV7" in body and "4321" in body
    )  # the response has them; the line must not
    record = _one(lines)
    assert record["route"] == "/api/portfolio"
    assert record["sql_count"] == len(seen) > 0
    for value in PRIVATE:
        assert value not in lines[0]


def test_each_request_counts_only_its_own_sql(memory_db, timed):
    client, lines = timed
    with memory_db.connect() as conn:  # outside any request: not counted anywhere
        conn.execute(text("SELECT 1"))
    client.get("/api/health")
    client.get("/api/portfolio")
    health, portfolio = (json.loads(line) for line in lines)
    assert health["route"] == "/api/health"
    seen = _count_statements(memory_db)
    client.get("/api/portfolio")
    again = json.loads(lines[-1])
    assert again["sql_count"] == len(seen) == portfolio["sql_count"]


def test_unmatched_path_is_not_logged_by_value(memory_db, timed):
    client, lines = timed
    response = client.get("/api/no-such/PRIV7")
    assert response.status_code == 404
    record = _one(lines)
    assert record["route"] == "(unmatched)"
    assert record["status"] == 404 and record["outcome"] == "ok"
    assert "PRIV7" not in lines[0]


def test_proxy_id_is_kept_only_when_it_is_ours(memory_db, timed):
    client, lines = timed
    ours = "0123456789abcdef0123456789abcdef"
    client.get("/api/health", headers={"X-Request-Id": ours})
    client.get("/api/health", headers={"X-Request-Id": "user-PRIV7"})
    kept, replaced = (json.loads(line)["rid"] for line in lines)
    assert kept == ours
    assert replaced != "user-PRIV7" and re.fullmatch(r"[0-9a-f]{32}", replaced)


def test_cache_mark_and_errors():
    lines = []

    async def handler(scope, receive, send):
        perf_timing.mark_cache(True)
        if scope["path"] == "/boom":
            raise RuntimeError("boom")
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"{}"})

    async def cancelled(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"{", "more_body": True})
        raise asyncio.CancelledError

    async def run(app, path):
        async def receive():
            return {"type": "http.request", "body": b""}

        async def send(_message):
            return None

        scope = {"type": "http", "method": "GET", "path": path, "headers": []}
        await PerfTiming(app, emit=lines.append)(scope, receive, send)

    asyncio.run(run(handler, "/ok"))
    with pytest.raises(RuntimeError):
        asyncio.run(run(handler, "/boom"))
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(run(cancelled, "/slow"))
    ok, boom, cut = (json.loads(line) for line in lines)
    assert (ok["cache"], ok["status"], ok["outcome"]) == (True, 200, "ok")
    assert (boom["status"], boom["outcome"]) == (500, "error")
    assert (cut["status"], cut["outcome"]) == (200, "cancelled")
    perf_timing.mark_cache(False)  # outside a request: a no-op, not an error
    perf_timing.remove_sql_listeners()


def test_nested_timing_writes_one_line(memory_db):
    outer, inner = [], []
    client = TestClient(
        PerfTiming(PerfTiming(product_app, emit=inner.append), emit=outer.append)
    )
    response = client.get("/api/portfolio")
    assert len(outer) == 1 and inner == []
    assert json.loads(outer[0])["sql_count"] > 0
    assert response.headers.get_list("x-request-id") == [json.loads(outer[0])["rid"]]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, False),
        ("", False),
        ("off", False),
        ("0", False),
        ("on", True),
        ("ON", True),
        ("1", True),
        ("true", True),
    ],
)
def test_switch_values(value, expected):
    environ = {} if value is None else {config.PERF_TIMING_ENV: value}
    assert config.perf_timing_enabled(environ) is expected


def test_switch_refuses_other_values():
    with pytest.raises(ValueError, match="STOCK_PERF_TIMING"):
        config.perf_timing_enabled({config.PERF_TIMING_ENV: "yes please"})


def _middleware_of_app_main(value):
    env = dict(os.environ)
    env.pop(config.PERF_TIMING_ENV, None)
    if value is not None:
        env[config.PERF_TIMING_ENV] = value
    out = subprocess.run(
        [
            sys.executable,
            "-c",
            "from app.main import app; from sqlalchemy import event; from sqlalchemy.engine import Engine;"
            "from app import perf_timing as p;"
            "print([m.cls.__name__ for m in app.user_middleware]);"
            "print(event.contains(Engine, 'before_cursor_execute', p._before_cursor_execute))",
        ],
        cwd=BACKEND,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return out.stdout.split("\n")[:2]


def test_app_main_adds_timing_only_when_on():
    unset = _middleware_of_app_main(None)
    assert _middleware_of_app_main("off") == unset
    assert "PerfTiming" not in unset[0] and unset[1] == "False"
    on = _middleware_of_app_main("on")
    assert on[0].startswith("['PerfTiming', ")  # outermost
    assert on[0].replace("'PerfTiming', ", "") == unset[0]
