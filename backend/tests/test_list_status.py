"""熱門股名單狀態與「我的關注」（backend/app/list_status.py、GET /api/workbench/hot-stocks、
/mine，#1710）.

The databases are test_briefing_flow's (8 stocks over the 6 TAIEX sessions before D,
two industries and one theme, the two AI lists of D with one example of each status),
so each status here is the briefing's own answer for the same rows.

Rules: docs/spec/workbench.md「端點」, docs/spec/briefing_flow.md「名單狀態」.
"""

from __future__ import annotations

import json
from datetime import date, datetime

import pytest
import test_briefing_flow as before
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from test_perf_timing import (  # noqa: F401  (fixtures)
    _assert_private_free,
    _one,
    memory_db,
    skip_readiness,
    timed,
)

from app import group_flow as gf
from app import list_status as ls
from app import response_cache
from app.api import get_db, router
from app.db import Base, enable_sqlite_foreign_keys
from app.models import (
    AiListReading,
    GroupMembership,
    Instrument,
    PortfolioPosition,
    TrackingPlan,
)
from worker import briefing_flow as flow

D, T = before.D, before.T
STATUS_KEYS = {"code", "label", "detail"}
CUTOFF = datetime(2026, 12, 17, 0, 15)  # test_briefing_flow's reading cutoff
EARLIER = datetime(2026, 12, 16, 12, 0)  # a pool computed before it


def _engine():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    enable_sqlite_foreign_keys(engine)
    Base.metadata.create_all(engine)
    return engine


@pytest.fixture
def engine():
    response_cache.install_write_listeners()
    engine = _engine()
    yield engine
    engine.dispose()


@pytest.fixture
def db(engine):
    with Session(engine, autoflush=False, expire_on_commit=False) as session:
        yield session


@pytest.fixture
def client(engine, monkeypatch):
    monkeypatch.setenv(response_cache.ENABLED_ENV, "0")
    app = FastAPI()
    app.include_router(router)

    def override():
        session = Session(engine, autoflush=False, expire_on_commit=False)
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    with TestClient(app) as test_client:
        yield test_client


def _hot_statuses(section, key):
    """{(board, group, instrument): {kind: status}} of a briefing section (``hot``) or
    of the endpoint's answer (``groups``)."""

    out = {}
    for board, hot in section["boards"].items():
        for group in hot[key]:
            for stock in group["representatives"]:
                out[(board, group["group_id"], stock["instrument_id"])] = stock[
                    "status"
                ]
    return out


# --- AC-1: the briefing's statuses, stock by stock ---------------------------------------


def test_each_hot_stock_has_the_briefings_status(db):
    ids = before._market(db)
    before._lists(db, ids)
    section = flow.compute(db, D)
    answer = ls.hot_stocks(db, D)
    expected = _hot_statuses(section, "hot")
    got = _hot_statuses(answer, "groups")
    assert got == expected
    assert len(got) == 9  # 2 industries and 1 theme, 3 representatives each
    codes = {
        status["code"] for statuses in got.values() for status in statuses.values()
    }
    # The fixture's hold list has one stock of each status, all of them representatives.
    assert {ls.SELECTED, ls.RISK, ls.LEVELS, ls.RANKED, ls.OUTSIDE, ls.CAPPED} <= codes
    for statuses in got.values():
        assert set(statuses) == {ls.SHORT, ls.HOLD}
        for status in statuses.values():
            assert set(status) == STATUS_KEYS
    # The groups, ranks and representatives are the briefing's, in its order.
    for board, hot in section["boards"].items():
        mine = answer["boards"][board]
        assert [g["group_id"] for g in mine["groups"]] == [
            g["group_id"] for g in hot["hot"]
        ]
        assert [g["rank"] for g in mine["groups"]] == [g["rank"] for g in hot["hot"]]
        assert mine["rank_date"] == hot["rank_date"]
        assert mine["empty_reason"] == hot["empty_reason"]
        for group, theirs in zip(mine["groups"], hot["hot"]):
            for stock, their in zip(
                group["representatives"], theirs["representatives"]
            ):
                for key in ("instrument_id", "exchange", "symbol", "name", "turnover"):
                    assert stock[key] == their[key]
    # The lists' states are the briefing's (#1603 app.ai_list.briefing).
    for kind in ls.KINDS:
        assert answer["lists"][kind]["briefing"] == section["lists"][kind]["briefing"]
        assert answer["lists"][kind]["list_date"] == section["lists"][kind]["list_date"]
    assert answer["session_date"] == D.isoformat()
    assert answer["data_date"] == T.isoformat()
    assert answer["inference"] == "推論"
    assert answer["empty_reason"] is None


def test_an_unmade_list_says_so_with_its_reason(db):
    ids = before._market(db)
    before._lists(db, ids)  # the short list failed: rate_limited
    answer = ls.hot_stocks(db, D)
    short = answer["lists"][ls.SHORT]
    assert short["status"] == "failed"
    assert short["briefing"]["state"] == "failed"
    reason = short["reason_text"]
    assert reason
    for statuses in _hot_statuses(answer, "groups").values():
        status = statuses[ls.SHORT]
        assert status == {
            "code": ls.NO_DATA,
            "label": "無資料",
            "detail": f"今天名單未產出（{reason}）",
        }


def test_what_cannot_be_read_is_no_data_with_a_reason(db):
    ids = before._market(db)
    # A done hold list without any pool of its list date, and no short list at all.
    before._reading(db, "hold", payload={"candidates": []})
    db.commit()
    answer = ls.hot_stocks(db, D)
    for statuses in _hot_statuses(answer, "groups").values():
        assert statuses[ls.HOLD]["code"] == ls.NO_DATA
        assert statuses[ls.HOLD]["detail"] == f"{T} 沒有候選池紀錄"
        assert statuses[ls.SHORT]["code"] == ls.NO_DATA
        assert statuses[ls.SHORT]["detail"].startswith("今天名單未產出（")
    assert answer["lists"][ls.SHORT]["status"] == "missing"
    assert ids  # the market is there: only the lists are missing


def test_without_any_reading_or_session_the_answer_says_why(db):
    answer = ls.hot_stocks(db, None)
    assert answer["session_date"] is None
    assert answer["empty_reason"] == ls.NO_LIST_DAY
    assert answer["boards"] == {}
    # A list day before any TAIEX session: no T.
    before._reading(db, "hold", status="failed", reason="timeout")
    db.commit()
    answer = ls.hot_stocks(db, None)
    assert answer["session_date"] == D.isoformat()
    assert answer["data_date"] is None
    assert answer["empty_reason"] == ls.NO_TAIEX


def test_the_default_day_is_the_latest_with_an_ended_reading(db, monkeypatch):
    ids = before._market(db)
    before._lists(db, ids)
    # A later day's reading that is still running has no answer yet.
    monkeypatch.setattr(before, "D", date(2026, 12, 18))
    before._reading(db, "hold", status="running")
    monkeypatch.undo()
    db.commit()
    assert ls.latest_list_day(db) == D
    assert ls.hot_stocks(db, None) == ls.hot_stocks(db, D) | {
        "requested_session_date": None
    }


# --- AC-3: each list reads its own pool ------------------------------------------------


def _done_without_run_ids(db, kind, symbols):
    """A done list of KIND whose input names no pool run (the list date's run of its
    own versions, computed by the cutoff, is read)."""

    candidates = [{"exchange": "TWSE", "symbol": s} for s in symbols]
    before._reading(db, kind, payload={"candidates": candidates})


@pytest.mark.parametrize(
    ("kind", "own", "other"),
    [
        (ls.SHORT, "short_pool_v1", "candidate_pool_v2"),
        (ls.HOLD, "candidate_pool_v2", "short_pool_v1"),
    ],
)
def test_another_pools_run_of_the_same_day_changes_nothing(db, kind, own, other):
    ids = before._market(db)
    before._pool(
        db,
        own,
        [(ids["B3"], True, None, 1), (ids["B2"], False, "cap", None)],
        computed_at=EARLIER,
    )
    _done_without_run_ids(db, kind, ["B3"])
    db.commit()
    first = ls.hot_stocks(db, D)
    by_symbol = {
        stock["symbol"]: stock["status"][kind]["code"]
        for hot in first["boards"].values()
        for group in hot["groups"]
        for stock in group["representatives"]
    }
    assert by_symbol["B3"] == ls.RANKED
    assert by_symbol["B2"] == ls.CAPPED
    assert by_symbol["A1"] == ls.OUTSIDE
    # The other pool of the same day names every stock, selected: not this list's.
    before._pool(
        db,
        other,
        [(i, True, None, k) for k, i in enumerate(sorted(ids.values()), start=1)],
        computed_at=EARLIER,
    )
    db.commit()
    assert ls.hot_stocks(db, D) == first
    versions = first["lists"][kind]["pool_versions"]
    assert own in versions and other not in versions


# --- the user's stocks -----------------------------------------------------------------


def _plan(db, instrument_id, status="pending", cancelled=None):
    db.add(
        TrackingPlan(
            instrument_id=instrument_id,
            source_kind="signal",
            strategy="fixture",
            tracking_version="fixture",
            plan_date=T,
            entry_type="pullback",
            status=status,
            cancelled_at=cancelled,
        )
    )


def _mine_rows(db, ids):
    db.add(PortfolioPosition(instrument_id=ids["A1"], shares=1000))
    db.add(PortfolioPosition(instrument_id=ids["O1"], shares=0))  # sold: not held
    _plan(db, ids["B1"])
    _plan(db, ids["A2"], status="triggered")
    _plan(db, ids["X1"], status="cancelled", cancelled=datetime(2026, 12, 16))
    _plan(db, ids["B2"], status="expired")
    for symbol in ("A1", "O1"):
        db.get(Instrument, ids[symbol]).is_watchlisted = True
    db.commit()


def test_mine_lists_holdings_open_plans_and_the_watchlist(db):
    ids = before._market(db)
    before._lists(db, ids)
    _mine_rows(db, ids)
    answer = ls.mine(db, None)
    assert answer["session_date"] == D.isoformat()
    assert answer["data_date"] == T.isoformat()
    rows = [(s["symbol"], s["sources"]) for s in answer["stocks"]]
    assert rows == [
        ("A1", ["holding", "watchlist"]),
        ("A2", ["plan"]),
        ("B1", ["plan"]),
        ("O1", ["watchlist"]),
    ]
    by_symbol = {s["symbol"]: s for s in answer["stocks"]}
    assert by_symbol["A1"]["industry_ids"] == ["ind_a"]
    assert by_symbol["A1"]["theme_ids"] == ["th_x"]
    assert by_symbol["O1"]["industry_ids"] == [] and by_symbol["O1"]["theme_ids"] == []
    # The statuses are status_of's for the same lists.
    lists, _ = ls.day_lists(db, D)
    for stock in answer["stocks"]:
        for kind in ls.KINDS:
            expected = ls.status_of(
                lists[kind], stock["instrument_id"], "TWSE", stock["symbol"]
            )
            assert stock["status"][kind] == expected.as_dict()
    assert by_symbol["A1"]["status"][ls.HOLD]["code"] == ls.SELECTED
    assert by_symbol["O1"]["status"][ls.HOLD]["code"] == ls.OUTSIDE


def test_a_membership_with_two_spans_over_t_is_one_group_id(db):
    """The membership key has valid_from: two spans of one group and stock may both
    cover T (PR #1718 review 2); the group is listed once."""

    ids = before._market(db)
    db.add(
        GroupMembership(
            group_id="ind_a", instrument_id=ids["A1"], valid_from=date(2026, 6, 1)
        )
    )
    db.add(PortfolioPosition(instrument_id=ids["A1"], shares=1000))
    db.commit()
    (stock,) = ls.mine(db, D)["stocks"]
    assert stock["industry_ids"] == ["ind_a"]
    assert stock["theme_ids"] == ["th_x"]


def test_the_hot_groups_and_representatives_count_as_the_briefings():
    """The AC-1 fixture has fewer than 5 groups a board: the counts are locked here
    (PR #1718 review 1)."""

    assert gf.TOP_GROUPS == flow.TOP_GROUPS == 5
    assert gf.REPRESENTATIVES == flow.REPRESENTATIVES == 3


def test_mine_without_any_stock_or_list(db):
    answer = ls.mine(db, None)
    assert answer["stocks"] == []
    assert answer["empty_reason"] == ls.NO_LIST_DAY


# --- AC-2: the routes, their cache classes and no personal field in the shared one -----


def test_the_routes_are_classed():
    assert response_cache.route_class("/api/workbench/hot-stocks") == "shared"
    assert response_cache.route_class("/api/workbench/mine") == "personal"


def test_mine_is_no_store_and_hot_stocks_ignores_personal_data(engine, client):
    with Session(engine, autoflush=False, expire_on_commit=False) as db:
        ids = before._market(db)
        before._lists(db, ids)
    plain = client.get("/api/workbench/hot-stocks")
    assert plain.status_code == 200, plain.text
    body = plain.json()
    text = json.dumps(body)
    for word in ("holding", "watchlist", "sources", "plan_id", "is_watchlisted"):
        assert word not in text
    with Session(engine, autoflush=False, expire_on_commit=False) as db:
        _mine_rows(db, ids)
    assert client.get("/api/workbench/hot-stocks").json() == body
    # A personal filter is no parameter of it: the answer is the same.
    asked = client.get(
        "/api/workbench/hot-stocks", params={"held_only": "1", "watchlist_only": "1"}
    )
    assert asked.json() == body
    mine = client.get("/api/workbench/mine")
    assert mine.status_code == 200, mine.text
    assert mine.headers["cache-control"] == "private, no-store"
    assert [s["symbol"] for s in mine.json()["stocks"]] == ["A1", "A2", "B1", "O1"]


def test_a_given_session_date_and_a_bad_one(engine, client):
    with Session(engine, autoflush=False, expire_on_commit=False) as db:
        ids = before._market(db)
        before._lists(db, ids)
    for route in ("hot-stocks", "mine"):
        given = client.get(
            f"/api/workbench/{route}", params={"session_date": D.isoformat()}
        ).json()
        assert given["session_date"] == given["requested_session_date"] == D.isoformat()
        bad = client.get(
            f"/api/workbench/{route}", params={"session_date": "2026-02-30"}
        )
        assert bad.status_code == 422


@pytest.mark.parametrize("route", ["hot-stocks", "mine"])
def test_the_get_writes_nothing(engine, client, route):
    with Session(engine, autoflush=False, expire_on_commit=False) as db:
        ids = before._market(db)
        before._lists(db, ids)
        _mine_rows(db, ids)
    statements: list[str] = []

    def seen(_conn, _cursor, statement, *_args):
        statements.append(statement)

    stamp = response_cache.write_stamp(engine)
    event.listen(engine, "after_cursor_execute", seen)
    try:
        assert client.get(f"/api/workbench/{route}").status_code == 200
    finally:
        event.remove(engine, "after_cursor_execute", seen)
    assert statements, "the listener saw no statement"
    writes = [
        s
        for s in statements
        if s.lstrip().upper().startswith(response_cache.WRITE_VERBS)
    ]
    assert writes == []
    assert response_cache.write_stamp(engine) == stamp


# --- AC-4: the timing line holds no personal or query value ----------------------------


@pytest.mark.parametrize("route", ["/api/workbench/hot-stocks", "/api/workbench/mine"])
def test_the_timing_line_holds_no_holding_or_query_value(memory_db, timed, route):  # noqa: F811
    client, lines = timed
    with Session(memory_db) as db:
        instrument = db.query(Instrument).filter(Instrument.symbol == "PRIV7").one()
        instrument.is_watchlisted = True
        db.add(
            AiListReading(
                **{
                    "session_date": date(2026, 9, 4),
                    "list_date": date(2026, 9, 3),
                    "role": "champion",
                    "list_kind": "hold",
                    "sequence": 1,
                    "trigger": "scheduler",
                    "prompt_version": "ai_hold_v1",
                    "prompt_sha256": "0" * 64,
                    "schema_sha256": "0" * 64,
                    "model_alias": "opus",
                    "pool_phase": "evening",
                    "cutoff_at": CUTOFF,
                    "input_hash": "0" * 64,
                    "input_json": {},
                    "status": "failed",
                    "reason": "timeout",
                    "attempts": 1,
                    "duration_ms": 1,
                    "started_at": CUTOFF,
                    "finished_at": CUTOFF,
                }
            )
        )
        db.commit()
    response = client.get(route, params={"session_date": "2026-09-04"})
    assert response.status_code == 200, response.text
    if route.endswith("mine"):
        assert "PRIV7" in response.text  # the answer has it; the line must not
    record = _one(lines)
    assert record["route"] == route
    _assert_private_free(lines[0])
