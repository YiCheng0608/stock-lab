"""The shared response cache and the cache headers of the product API (#1666 AC-1).

Same data date, version and writes: the second request is answered from the cache without computing. A newer data
date, another program version, any committed write (in this process or in another one on the same file) or the TTL is a
miss. Personal answers (holdings, plans, the risk setting, a watchlist filter) are never kept and say no-store, so a
request with another identity always gets its own data. Rules: docs/spec/api_cache.md.
"""

from __future__ import annotations

import re
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import api, response_cache
from app.clock import utcnow
from app.api import get_db, router
from app.db import Base
from app.models import IngestionRun, Instrument, PortfolioPosition
from test_plan_tracking import PLAN_DAY, add_bars, fresh_session, sessions_after
from test_plan_tracking import stock as add_stock

DAYS = sessions_after(PLAN_DAY, 5)


def _run(db, day) -> None:
    db.add(
        IngestionRun(
            run_type="collect",
            source="official",
            run_date=day,
            status="success",
            records=1,
            data_as_of=day.isoformat(),
        )
    )


@pytest.fixture(autouse=True)
def cache_on(monkeypatch):
    monkeypatch.setenv(response_cache.ENABLED_ENV, "1")
    monkeypatch.setenv("STOCK_GIT_HEAD", "a" * 40)
    monkeypatch.delenv(response_cache.TTL_ENV, raising=False)
    response_cache.CACHE.clear()
    yield
    response_cache.CACHE.clear()


@pytest.fixture
def db():
    with fresh_session() as session:
        instrument = add_stock(session)
        add_bars(session, instrument, [(day, (99.0, 99.5, 98.5, 99.0)) for day in DAYS])
        _run(session, DAYS[-2])
        session.commit()
        yield session


def _client(engine):
    """A client whose every request opens its own session on ``engine``, as get_db does."""
    app = FastAPI()
    app.include_router(router)

    def override():
        session = Session(engine, autoflush=False, expire_on_commit=False)
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    return TestClient(app)


@pytest.fixture
def client(db):
    with _client(db.get_bind()) as test_client:
        yield test_client


@pytest.fixture
def summary_calls(monkeypatch):
    """How many times /api/home/summary was really computed."""
    calls = []
    real = api._home_header

    def counted(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(api, "_home_header", counted)
    return calls


# ---- shared: hit while nothing changed ----


def test_same_data_date_and_version_is_a_hit(client, summary_calls):
    first = client.get("/api/home/summary")
    second = client.get("/api/home/summary")
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    assert (first.headers["x-cache"], second.headers["x-cache"]) == ("miss", "hit")
    assert len(summary_calls) == 1
    assert first.headers["etag"] == second.headers["etag"]
    assert first.headers["x-data-date"] == DAYS[-2].isoformat()
    assert first.headers["x-data-version"] == second.headers["x-data-version"]
    assert first.headers["cache-control"] == "private, no-cache"


def test_the_query_is_part_of_the_key_in_any_order(client):
    a = client.get("/api/stocks?page=1&page_size=5")
    b = client.get("/api/stocks?page_size=5&page=1")
    c = client.get("/api/stocks?page=1&page_size=6")
    assert (a.headers["x-cache"], b.headers["x-cache"], c.headers["x-cache"]) == (
        "miss",
        "hit",
        "miss",
    )


def test_each_path_parameter_is_its_own_answer(db, client):
    # PR #1683 CI: the key held the route template, so /strategy-lists/x4 answered with h2's list.
    other = add_stock(db, "9102")
    add_bars(db, other, [(day, (50.0, 50.5, 49.5, 50.0)) for day in DAYS])
    db.commit()
    response_cache.CACHE.clear()
    h2 = client.get("/api/strategy-lists/h2")
    x4 = client.get("/api/strategy-lists/x4")
    assert (h2.headers["x-cache"], x4.headers["x-cache"]) == ("miss", "miss")
    assert h2.json() != x4.json()
    a = client.get("/api/stocks/TWSE/9101/bars?interval=day&limit=5")
    b = client.get("/api/stocks/TWSE/9102/bars?interval=day&limit=5")
    assert (a.headers["x-cache"], b.headers["x-cache"]) == ("miss", "miss")
    assert a.json() != b.json()
    assert (
        client.get("/api/stocks/TWSE/9102/bars?interval=day&limit=5").json() == b.json()
    )


def test_if_none_match_with_the_current_tag_is_a_304(client, summary_calls):
    etag = client.get("/api/home/summary").headers["etag"]
    again = client.get("/api/home/summary", headers={"If-None-Match": etag})
    assert again.status_code == 304
    assert again.content == b""
    assert again.headers["etag"] == etag
    assert len(summary_calls) == 1


# ---- shared: miss when the data date, the version or a write changes ----


def test_a_weak_tag_from_nginx_gzip_is_a_304(client, summary_calls):
    # PR #1683 review 3: nginx's gzip rewrites the strong tag as W/"…"; the browser sends that back.
    etag = client.get("/api/home/summary").headers["etag"]
    again = client.get(
        "/api/home/summary", headers={"If-None-Match": f'"other", W/{etag}'}
    )
    assert again.status_code == 304
    assert again.headers["x-cache"] == "revalidated"
    other = client.get("/api/home/summary", headers={"If-None-Match": 'W/"other"'})
    assert other.status_code == 200
    assert len(summary_calls) == 1


def test_the_kept_bodies_stay_under_the_byte_limit():
    cache = response_cache.ResponseCache()

    def entry(size: int) -> response_cache.Entry:
        return response_cache.Entry(
            b"x" * size, "application/json", '"t"', None, "v", 0.0
        )

    cache.put("a", entry(40), max_entries=10, max_bytes=100)
    cache.put("b", entry(40), max_entries=10, max_bytes=100)
    cache.put("c", entry(40), max_entries=10, max_bytes=100)
    assert cache.keys() == ["b", "c"]
    assert cache.size() == 80
    cache.put("c", entry(10), max_entries=10, max_bytes=100)
    assert cache.size() == 50
    cache.put("huge", entry(101), max_entries=10, max_bytes=100)
    assert "huge" not in cache.keys()
    assert cache.size() == 50


def test_a_newer_data_date_is_a_miss(client, db, summary_calls):
    old = client.get("/api/home/summary")
    _run(db, DAYS[-1])
    db.commit()
    new = client.get("/api/home/summary")
    assert new.headers["x-cache"] == "miss"
    assert len(summary_calls) == 2
    assert (old.headers["x-data-date"], new.headers["x-data-date"]) == (
        DAYS[-2].isoformat(),
        DAYS[-1].isoformat(),
    )
    assert new.json()["as_of"] == DAYS[-1].isoformat()
    assert old.headers["etag"] != new.headers["etag"]
    assert old.headers["x-data-version"] != new.headers["x-data-version"]
    # The old tag no longer revalidates.
    assert (
        client.get(
            "/api/home/summary", headers={"If-None-Match": old.headers["etag"]}
        ).status_code
        == 200
    )


def test_another_program_version_is_a_miss(client, monkeypatch, summary_calls):
    old = client.get("/api/home/summary")
    monkeypatch.setenv("STOCK_GIT_HEAD", "b" * 40)
    new = client.get("/api/home/summary")
    assert new.headers["x-cache"] == "miss"
    assert len(summary_calls) == 2
    assert old.headers["etag"] != new.headers["etag"]
    assert old.headers["x-data-version"] != new.headers["x-data-version"]


def test_a_write_on_the_same_date_is_a_miss(client, db):
    before = client.get("/api/stocks").json()
    db.add(Instrument(exchange="TWSE", symbol="9102", name="名9102", status="active"))
    db.commit()
    after = client.get("/api/stocks")
    assert after.headers["x-cache"] == "miss"
    assert after.headers["x-data-date"] == DAYS[-2].isoformat()
    assert len(after.json()["items"]) == len(before["items"]) + 1


def test_a_write_by_another_process_on_the_file_is_a_miss(tmp_path):
    # The scheduler commits through its own engine: the file and its WAL move, this process counted nothing.
    url = f"sqlite:///{tmp_path / 'stock.db'}"
    api_engine = create_engine(url, connect_args={"check_same_thread": False})
    scheduler_engine = create_engine(url)
    Base.metadata.create_all(api_engine)
    with Session(scheduler_engine) as writer:
        writer.add(
            Instrument(exchange="TWSE", symbol="9101", name="名9101", status="active")
        )
        _run(writer, DAYS[-2])
        writer.commit()
    with _client(api_engine) as client:
        first = client.get("/api/stocks")
        assert client.get("/api/stocks").headers["x-cache"] == "hit"
        with Session(scheduler_engine) as writer:
            writer.add(
                Instrument(
                    exchange="TWSE", symbol="9102", name="名9102", status="active"
                )
            )
            writer.commit()
        after = client.get("/api/stocks")
    assert after.headers["x-cache"] == "miss"
    assert len(after.json()["items"]) == len(first.json()["items"]) + 1
    api_engine.dispose()
    scheduler_engine.dispose()


def test_a_rolled_back_write_is_still_a_hit(client, db):
    client.get("/api/stocks")
    db.add(Instrument(exchange="TWSE", symbol="9103", name="名9103", status="active"))
    db.flush()
    db.rollback()
    assert client.get("/api/stocks").headers["x-cache"] == "hit"


def test_an_entry_older_than_the_ttl_is_a_miss(client, monkeypatch):
    client.get("/api/stocks")
    clock = [response_cache.time.monotonic() + 301]
    monkeypatch.setattr(response_cache.time, "monotonic", lambda: clock[0])
    assert client.get("/api/stocks").headers["x-cache"] == "miss"


def test_a_new_taipei_day_is_a_miss(client, monkeypatch):
    client.get("/api/stocks")
    later = utcnow() + timedelta(days=1)
    monkeypatch.setattr(response_cache, "utcnow", lambda: later)
    assert client.get("/api/stocks").headers["x-cache"] == "miss"


def test_another_database_never_shares_an_entry(db):
    with fresh_session() as other:
        with _client(db.get_bind()) as first, _client(other.get_bind()) as second:
            assert first.get("/api/stocks").headers["x-cache"] == "miss"
            answer = second.get("/api/stocks")
    assert answer.headers["x-cache"] == "miss"
    assert answer.json()["items"] == []


def test_errors_are_not_kept(client):
    assert client.get("/api/strategy-lists/nope").status_code == 404
    assert client.get("/api/strategy-lists/nope").headers.get("x-cache") is None
    assert not any("/api/strategy-lists" in key for key in response_cache.CACHE.keys())


# ---- personal: never kept, never shared ----


def _position(db, symbol: str) -> None:
    instrument = Instrument(
        exchange="TWSE", symbol=symbol, name=f"名{symbol}", status="active"
    )
    db.add(instrument)
    db.flush()
    db.add(
        PortfolioPosition(
            instrument_id=instrument.id,
            shares=1000,
            shares_integer=1000,
            average_cost=50.0,
        )
    )
    db.commit()


@pytest.mark.parametrize(
    "path",
    [
        "/api/home/holdings",
        "/api/dashboard",
        "/api/portfolio",
        "/api/tracking",
        "/api/actions",
        "/api/ai-list",
        "/api/stocks?watchlist_only=true",
        "/api/stocks/TWSE/9101",
    ],
)
def test_personal_answers_are_no_store_and_never_kept(client, path):
    first = client.get(path, headers={"Authorization": "Bearer A"})
    second = client.get(path, headers={"Authorization": "Bearer B"})
    assert first.status_code == second.status_code == 200, first.text
    for response in (first, second):
        assert response.headers["cache-control"] == "private, no-store"
        assert "etag" not in response.headers and "x-cache" not in response.headers
    assert response_cache.CACHE.keys() == []


def test_another_identity_gets_its_own_holdings(client, db):
    _position(db, "2330")
    mine = client.get(
        "/api/portfolio", headers={"Authorization": "Bearer A", "Cookie": "who=A"}
    ).json()
    # The other identity's data: A's position gone, B's in its place (one database, as on this single-user host).
    db.query(PortfolioPosition).delete()
    db.commit()
    _position(db, "2317")
    theirs = client.get(
        "/api/portfolio", headers={"Authorization": "Bearer B", "Cookie": "who=B"}
    ).json()
    assert [row["instrument"]["symbol"] for row in mine["items"]] == ["2330"]
    assert [row["instrument"]["symbol"] for row in theirs["items"]] == ["2317"]


def test_the_watchlist_filter_is_personal_but_false_is_shared(client):
    assert (
        client.get("/api/stocks?watchlist_only=false").headers["cache-control"]
        == "private, no-cache"
    )
    assert (
        client.get("/api/stocks?watchlist_only=1").headers["cache-control"]
        == "private, no-store"
    )


# ---- off: every request computed again ----


def test_off_computes_every_request_and_sends_no_shared_header(
    client, monkeypatch, summary_calls
):
    monkeypatch.setenv(response_cache.ENABLED_ENV, "0")
    first = client.get("/api/home/summary")
    second = client.get("/api/home/summary")
    assert len(summary_calls) == 2
    assert "etag" not in first.headers and "x-cache" not in second.headers
    assert response_cache.CACHE.keys() == []
    # Personal answers still say no-store.
    assert (
        client.get("/api/home/holdings").headers["cache-control"] == "private, no-store"
    )


def test_every_listed_route_exists():
    paths = {route.path for route in router.routes}
    missing = (response_cache.SHARED_ROUTES | response_cache.PERSONAL_ROUTES) - paths
    assert not missing
    assert not response_cache.SHARED_ROUTES & response_cache.PERSONAL_ROUTES


def test_cors_exposes_the_cache_headers():
    app = FastAPI()
    api.configure_cors(app, ["http://localhost:5173"])
    app.include_router(router)
    with TestClient(app) as client:
        response = client.get(
            "/api/health", headers={"Origin": "http://localhost:5173"}
        )
    exposed = {
        name.strip().lower()
        for name in response.headers["access-control-expose-headers"].split(",")
    }
    assert {"etag", "x-data-date", "x-data-version", "x-cache"} <= exposed


def test_shared_routes_with_personal_fields_are_the_ones_the_spec_marks():
    """PR #1683 review 2: a shared answer with fields derived from holdings, plans or the watchlist is listed and marked."""

    assert response_cache.PERSONAL_FIELD_ROUTES == {"/api/stocks", "/api/candidates"}
    assert response_cache.PERSONAL_FIELD_ROUTES <= response_cache.SHARED_ROUTES
    spec = (Path(__file__).resolve().parents[2] / "docs/spec/api_cache.md").read_text(
        encoding="utf-8"
    )
    marked = set(re.findall(r"`(/api/[^`]+)`（含個人推導欄位）", spec))
    section = spec.split("### 欄位", 1)[1].split("\n## ", 1)[0]
    listed = set(re.findall(r"^\| `(/api/[^`]+)` \|", section, flags=re.M))
    assert marked == listed == set(response_cache.PERSONAL_FIELD_ROUTES)


def test_saving_a_holding_changes_the_directory_answer(client):
    """The write stamp moves with the save, so the directory's derived fields are computed again."""

    before = client.get("/api/stocks")
    saved = client.post(
        "/api/portfolio",
        json={
            "exchange": "TWSE",
            "symbol": "9101",
            "quantity": 1,
            "unit": "lot",
            "average_cost": 99,
        },
    )
    assert saved.status_code in (200, 201), saved.text
    after = client.get("/api/stocks")
    assert (before.headers["x-cache"], after.headers["x-cache"]) == ("miss", "miss")
    assert before.headers["etag"] != after.headers["etag"]


def test_the_workbench_routes_keep_personal_data_apart():
    """#1710 AC-2: ``mine`` is personal (no-store); the shared workbench routes take no personal filter, so no request
    can turn them personal or key them by a holding."""

    assert "/api/workbench/mine" in response_cache.PERSONAL_ROUTES
    shared = {
        path
        for path in response_cache.SHARED_ROUTES
        if path.startswith("/api/workbench/")
    }
    assert {"/api/workbench/flow", "/api/workbench/hot-stocks"} <= shared
    assert not shared & response_cache.PERSONAL_FIELD_ROUTES
    for route in router.routes:
        if route.path in shared:
            names = {param.alias for param in route.dependant.query_params}
            assert not names & response_cache.PERSONAL_QUERY, route.path
