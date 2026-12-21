"""族群資金流與 5／10／20 日輪動（backend/app/group_flow.py、GET /api/workbench/flow，#1709）.

An in-memory database of 10 stocks over 21 TAIEX sessions (T and the 20 before it):
three industries and one theme, with turnover and closes chosen so that each window
gives its own hand-computed share change and relative strength.

Turnover (each day's total is 2,000):

| days      | A1..A3 each | B1..B3 each | X1  | C1, C2 each | O1    |
| S0..S9    | 50          | 100         | 100 | 100         | 1,250 |
| S10..S14  | 100         | 100         | 100 | 100         | 1,100 |
| S15..S19  | 150         | 100         | 100 | 100         | 950   |
| T (S20)   | 200         | 50          | 120 | 100         | 930   |

Closes: A members 5.5 (S0..S9), 8.8 (S10..S14), 10 (S15..S19), 11 (T); B members 10,
then 9 on T; X1, C1, C2 and O1 10 throughout; TAIEX 100, then 101 on T.

Rules: docs/spec/workbench.md「5／10／20 日輪動」「端點」.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import group_flow as gf
from app import response_cache
from app.api import get_db, router
from app.db import Base, enable_sqlite_foreign_keys
from app.models import (
    CorporateAction,
    GroupDailyScore,
    GroupMembership,
    IngestionRun,
    Instrument,
    MarketBar,
    MarketSummary,
    PortfolioPosition,
    ThemeGroup,
    ThemeHeatRun,
    ThemeHeatScore,
)

SESSIONS = []
_day = date(2026, 11, 16)
while len(SESSIONS) < 21:
    if _day.weekday() < 5:
        SESSIONS.append(_day)
    _day += timedelta(days=1)
T = SESSIONS[-1]


def _phase(k: int) -> int:
    """0 for S0..S9, 1 for S10..S14, 2 for S15..S19, 3 for T."""
    return 0 if k < 10 else 1 if k < 15 else 2 if k < 20 else 3


# symbol: (turnover per phase, close per phase)
STOCKS = {
    "A1": ((50, 100, 150, 200), (5.5, 8.8, 10.0, 11.0)),
    "A2": ((50, 100, 150, 200), (5.5, 8.8, 10.0, 11.0)),
    "A3": ((50, 100, 150, 200), (5.5, 8.8, 10.0, 11.0)),
    "B1": ((100, 100, 100, 50), (10.0, 10.0, 10.0, 9.0)),
    "B2": ((100, 100, 100, 50), (10.0, 10.0, 10.0, 9.0)),
    "B3": ((100, 100, 100, 50), (10.0, 10.0, 10.0, 9.0)),
    "X1": ((100, 100, 100, 120), (10.0, 10.0, 10.0, 10.0)),
    "C1": ((100, 100, 100, 100), (10.0, 10.0, 10.0, 10.0)),
    "C2": ((100, 100, 100, 100), (10.0, 10.0, 10.0, 10.0)),
    "O1": ((1250, 1100, 950, 930), (10.0, 10.0, 10.0, 10.0)),
}
GROUPS = {
    "ind_a": ("official_industry", "甲產業", ("A1", "A2", "A3")),
    "ind_b": ("official_industry", "乙產業", ("B1", "B2", "B3")),
    "ind_c": ("official_industry", "丙產業", ("C1", "C2")),
    "th_x": ("theme", "跨業題材", ("A1", "B1", "X1")),
}


def _engine():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    enable_sqlite_foreign_keys(engine)
    Base.metadata.create_all(engine)
    return engine


@pytest.fixture
def db():
    engine = _engine()
    with Session(engine, autoflush=False, expire_on_commit=False) as session:
        yield session
    engine.dispose()


def _bar(db, instrument_id, day, close, turnover=0.0, status="available"):
    db.add(
        MarketBar(
            instrument_id=instrument_id,
            trading_date=day,
            open=close,
            high=close,
            low=close,
            close=close,
            adj_close=close,
            volume=1000,
            turnover=turnover,
            turnover_status=status,
            source="fixture",
        )
    )


def _market(db, theme_ranks: bool = True) -> dict[str, int]:
    taiex = Instrument(
        exchange="TWSE", symbol="TAIEX", name="加權指數", instrument_type="index"
    )
    db.add(taiex)
    db.flush()
    for day in SESSIONS:
        _bar(db, taiex.id, day, 101.0 if day == T else 100.0, status="unknown")
    ids = {}
    for symbol, (turnovers, closes) in STOCKS.items():
        stock = Instrument(
            exchange="TWSE", symbol=symbol, name=f"{symbol}名", instrument_type="stock"
        )
        db.add(stock)
        db.flush()
        ids[symbol] = stock.id
        for k, day in enumerate(SESSIONS):
            _bar(db, stock.id, day, closes[_phase(k)], float(turnovers[_phase(k)]))
    for group_id, (group_type, name, members) in GROUPS.items():
        db.add(ThemeGroup(id=group_id, name=name, group_type=group_type))
        db.flush()
        for symbol in members:
            db.add(
                GroupMembership(
                    group_id=group_id,
                    instrument_id=ids[symbol],
                    valid_from=date(2026, 1, 1),
                )
            )
    db.add(GroupDailyScore(group_id="ind_a", trading_date=T, rank=1))
    db.add(GroupDailyScore(group_id="ind_b", trading_date=T, rank=2))
    db.add(GroupDailyScore(group_id="ind_c", trading_date=T, rank=3))
    db.add(GroupDailyScore(group_id="ind_a", trading_date=SESSIONS[-6], rank=2))
    if theme_ranks:
        run = ThemeHeatRun(
            trading_date=T, version="theme_heat_v1", status="computed", news_status="x"
        )
        db.add(run)
        db.flush()
        db.add(
            ThemeHeatScore(
                run_id=run.id,
                trading_date=T,
                group_id="th_x",
                version="theme_heat_v1",
                rank=1,
                heat=0.9,
                quality="complete",
            )
        )
    db.commit()
    return ids


def _groups(section, board):
    return {g["group_id"]: g for g in section["boards"][board]["groups"]}


# --- AC-1: the formula, by hand ----------------------------------------------------------


def test_each_window_has_its_hand_computed_share_change_and_strength(db):
    _market(db)
    section = gf.workbench_flow(db, T)
    assert section["data_date"] == T.isoformat()
    assert section["sessions"] == [d.isoformat() for d in SESSIONS]
    assert section["windows"] == [5, 10, 20]
    assert section["total_turnover"] == pytest.approx(2000.0)
    industries = _groups(section, gf.INDUSTRY)
    assert list(industries) == ["ind_a", "ind_b", "ind_c"]  # by rank
    a = industries["ind_a"]
    # Shares 0.075 (S0..S9), 0.15 (S10..S14), 0.225 (S15..S19), 0.3 (T).
    assert a["share"] == pytest.approx(0.3)
    assert a["share_change_pp_5"] == pytest.approx(7.5)  # 0.3 − 0.225
    assert a["share_change_pp_10"] == pytest.approx(11.25)  # 0.3 − 0.1875
    assert a["share_change_pp_20"] == pytest.approx(16.875)  # 0.3 − 0.13125
    # Members 11 over 10 (1 and 5 sessions), 8.8 (10), 5.5 (20); TAIEX +1 % each.
    assert a["rs_1d"] == pytest.approx(0.09)
    assert a["rs_5d"] == pytest.approx(0.09)
    assert a["rs_10d"] == pytest.approx(0.24)
    assert a["rs_20d"] == pytest.approx(0.99)
    assert (a["trend_5"], a["trend_10"], a["trend_20"]) == (gf.WARMING,) * 3
    assert a["breadth"] == {"up": 3, "down": 0, "flat": 0}
    assert (a["members"], a["with_return"], a["turnover_missing"]) == (3, 3, 0)
    assert (a["rank"], a["prior_rank"]) == (1, 2)
    b = industries["ind_b"]
    for n in (5, 10, 20):
        assert b[f"share_change_pp_{n}"] == pytest.approx(-7.5)  # 0.075 − 0.15
        assert b[f"rs_{n}d"] == pytest.approx(-0.11)
        assert b[f"trend_{n}"] == gf.COOLING
    assert b["prior_rank"] is None
    x = _groups(section, gf.THEME)["th_x"]
    # A1 + B1 + X1: 0.125, 0.15, 0.175, then (200 + 50 + 120) / 2,000 = 0.185.
    assert x["share"] == pytest.approx(0.185)
    assert x["share_change_pp_5"] == pytest.approx(1.0)
    assert x["share_change_pp_10"] == pytest.approx(2.25)
    assert x["share_change_pp_20"] == pytest.approx(4.125)
    # Returns: 1 / 5 sessions (0.1 − 0.1 + 0) / 3, 10 (0.25 − 0.1 + 0) / 3,
    # 20 (1.0 − 0.1 + 0) / 3; TAIEX +1 %.
    assert x["rs_1d"] == pytest.approx(-0.01)
    assert x["rs_5d"] == pytest.approx(-0.01)
    assert x["rs_10d"] == pytest.approx(0.04)
    assert x["rs_20d"] == pytest.approx(0.29)
    assert (x["trend_5"], x["trend_10"], x["trend_20"]) == (
        gf.MIXED,
        gf.WARMING,
        gf.WARMING,
    )
    assert x["breadth"] == {"up": 1, "down": 1, "flat": 1}
    assert [s["symbol"] for s in x["representatives"]] == ["A1", "X1", "B1"]
    assert x["representatives"][0] == {
        "instrument_id": x["representatives"][0]["instrument_id"],
        "exchange": "TWSE",
        "symbol": "A1",
        "name": "A1名",
        "turnover": 200.0,
        "return_1d": pytest.approx(0.1),
    }
    industry = section["boards"][gf.INDUSTRY]
    assert industry["rank_source"] == "hot_group_v1"
    assert industry["rank_date"] == T.isoformat()
    assert industry["prior_rank_date"] == SESSIONS[-6].isoformat()
    assert industry["empty_reason"] is None
    # ind_c has 2 members with a return: not among the movers.
    assert industry["inflow"] == [
        {
            "group_id": "ind_a",
            "name": "甲產業",
            "share_change_pp_5": a["share_change_pp_5"],
        }
    ]
    assert [g["group_id"] for g in industry["outflow"]] == ["ind_b"]


def test_a_day_without_a_total_in_the_window_is_no_share_change(db):
    """S8 has no available turnover at all: no total, so the 20-session base has a
    missing day; the 5 and 10 are untouched."""

    _market(db)
    for bar in db.query(MarketBar).filter(MarketBar.trading_date == SESSIONS[8]):
        bar.turnover_status = "unknown"
    db.commit()
    a = _groups(gf.workbench_flow(db, T), gf.INDUSTRY)["ind_a"]
    assert a["share_change_pp_5"] == pytest.approx(7.5)
    assert a["share_change_pp_10"] == pytest.approx(11.25)
    assert a["share_change_pp_20"] is None
    assert a["rs_20d"] == pytest.approx(0.99)
    assert a["trend_20"] == gf.NO_DATA


@pytest.mark.parametrize(
    ("missing", "expected"),
    [
        # Each window's base is the N sessions before T: S19..S15 for 5, S19..S10 for
        # 10, S19..S0 for 20. A day just outside a base leaves that window alone.
        (9, {5: 7.5, 10: 11.25, 20: None}),
        (10, {5: 7.5, 10: None, 20: None}),
        (14, {5: 7.5, 10: None, 20: None}),
        (15, {5: None, 10: None, 20: None}),
    ],
)
def test_a_missing_total_at_each_base_edge(db, missing, expected):
    _market(db)
    for bar in db.query(MarketBar).filter(MarketBar.trading_date == SESSIONS[missing]):
        bar.turnover_status = "unknown"
    db.commit()
    a = _groups(gf.workbench_flow(db, T), gf.INDUSTRY)["ind_a"]
    for n, value in expected.items():
        if value is None:
            assert a[f"share_change_pp_{n}"] is None, n
            assert a[f"trend_{n}"] == gf.NO_DATA, n
        else:
            assert a[f"share_change_pp_{n}"] == pytest.approx(value), n


def test_a_member_missing_one_day_counts_nothing_that_day_and_no_zero(db):
    """One member's turnover is not available on S12: the day's share and total omit
    it (no 0 was measured); the base still has every day."""

    ids = _market(db)
    for bar in db.query(MarketBar).filter(
        MarketBar.instrument_id == ids["A1"], MarketBar.trading_date == SESSIONS[12]
    ):
        bar.turnover_status = "unknown"
    db.commit()
    a = _groups(gf.workbench_flow(db, T), gf.INDUSTRY)["ind_a"]
    # S12: 200 of 1,900; base of 10 = (0.15 * 4 + 200 / 1,900 + 0.225 * 5) / 10.
    base = (0.15 * 4 + 200 / 1900 + 0.225 * 5) / 10
    assert a["share_change_pp_10"] == pytest.approx((0.3 - base) * 100)
    assert a["share_change_pp_5"] == pytest.approx(7.5)


# --- #1734: members without any available turnover are no share, not 0 ---------------

# Six sessions (T last) of three members that fall 10 % on T while TAIEX is flat: with
# a share of 0 on T the group would read 退潮 (a negative change and strength).
_CLOSES = {1: [10.0] * 5 + [9.0], 2: [10.0] * 5 + [9.0], 3: [10.0] * 5 + [9.0]}
_TOTALS = [1000.0] * 6
_INDEX = [100.0] * 6


def test_shares_all_members_missing_is_none_not_zero():
    turnover = {1: [100.0] * 5 + [None], 2: [100.0] * 5 + [None], 3: [None] * 6}
    assert gf.shares(turnover, [1, 2, 3], _TOTALS) == [0.2] * 5 + [None]
    # A member that has no row at all counts as missing too.
    assert gf.shares({}, [1, 2], [1000.0, None]) == [None, None]


def test_a_group_with_no_member_turnover_on_t_is_no_share_change_or_trend():
    turnover = {i: [100.0] * 5 + [None] for i in (1, 2, 3)}
    flow = gf.group_flow(
        "g", gf.INDUSTRY, "g", [1, 2, 3], _CLOSES, turnover, _TOTALS, _INDEX
    )
    assert flow.share is None
    assert flow.prior_share == pytest.approx(0.3)
    assert flow.share_change is None
    assert flow.rs_n == pytest.approx(-0.1)  # the strength is still measured
    assert flow.trend == gf.NO_DATA
    assert flow.turnover_missing == 3
    figures = gf.rotation([1, 2, 3], _CLOSES, turnover, _TOTALS, _INDEX, (5,))
    assert (figures["share"], figures["share_change_pp_5"]) == (None, None)
    assert figures["trend_5"] == gf.NO_DATA


def test_a_day_with_no_member_turnover_in_the_base_is_no_base():
    turnover = {i: [100.0, None, 100.0, 100.0, 100.0, 100.0] for i in (1, 2, 3)}
    flow = gf.group_flow(
        "g", gf.INDUSTRY, "g", [1, 2, 3], _CLOSES, turnover, _TOTALS, _INDEX
    )
    assert flow.share == pytest.approx(0.3)
    assert (flow.prior_share, flow.share_change, flow.trend) == (None, None, gf.NO_DATA)


def test_some_members_missing_count_the_others_and_are_turnover_missing():
    turnover = {1: [100.0] * 6, 2: [100.0] * 5 + [50.0], 3: [100.0] * 5 + [None]}
    flow = gf.group_flow(
        "g", gf.INDUSTRY, "g", [1, 2, 3], _CLOSES, turnover, _TOTALS, _INDEX
    )
    assert flow.share == pytest.approx(0.15)  # 150 of 1,000, member 3 adds nothing
    assert flow.share_change == pytest.approx(-15.0)
    assert flow.turnover_missing == 1
    assert flow.trend == gf.COOLING


def test_a_day_without_a_total_is_none_whatever_the_members():
    turnover = {1: [100.0] * 6}
    assert gf.shares(turnover, [1], [1000.0, 0.0, None, 1000.0, 1000.0, 1000.0]) == [
        0.1,
        None,
        None,
        0.1,
        0.1,
        0.1,
    ]


def test_a_group_without_turnover_on_t_in_the_db_is_neither_inflow_nor_outflow(db):
    """ind_b's three members have T's close but no available turnover on T: no share,
    no change, 無資料, and not in outflow (with a share of 0 it led outflow)."""

    ids = _market(db)
    for symbol in ("B1", "B2", "B3"):
        for bar in db.query(MarketBar).filter(
            MarketBar.instrument_id == ids[symbol], MarketBar.trading_date == T
        ):
            bar.turnover_status = "unknown"
    db.commit()
    section = gf.workbench_flow(db, T)
    b = _groups(section, gf.INDUSTRY)["ind_b"]
    assert b["share"] is None
    for n in gf.WINDOWS:
        assert b[f"share_change_pp_{n}"] is None, n
        assert b[f"trend_{n}"] == gf.NO_DATA, n
    assert b["turnover_missing"] == 3
    board = section["boards"][gf.INDUSTRY]
    assert "ind_b" not in [g["group_id"] for g in board["outflow"]]
    assert "ind_b" not in [g["group_id"] for g in board["inflow"]]


def test_fewer_than_three_members_with_a_return_is_no_strength(db):
    _market(db)
    c = _groups(gf.workbench_flow(db, T), gf.INDUSTRY)["ind_c"]
    assert (c["members"], c["with_return"]) == (2, 2)
    for key in ("rs_1d", "rs_5d", "rs_10d", "rs_20d"):
        assert c[key] is None
    assert (c["trend_5"], c["trend_10"], c["trend_20"]) == (gf.NO_DATA,) * 3
    assert c["share"] == pytest.approx(0.1)  # the share needs no return


def test_a_rank_source_without_rows_is_a_board_without_data(db):
    _market(db, theme_ranks=False)
    theme = gf.workbench_flow(db, T)["boards"][gf.THEME]
    assert theme["empty_reason"] == "no_theme_heat_v1"
    assert theme["rank_date"] is None
    assert theme["prior_rank_date"] is None
    assert [g["rank"] for g in theme["groups"]] == [None]


def test_an_industry_board_without_hot_group_rows_is_without_data(db):
    _market(db)
    db.query(GroupDailyScore).filter(GroupDailyScore.trading_date == T).delete()
    db.commit()
    section = gf.workbench_flow(db, T)
    industry = section["boards"][gf.INDUSTRY]
    assert industry["empty_reason"] == "no_hot_group_v1"
    assert industry["rank_date"] is None
    assert [g["rank"] for g in industry["groups"]] == [None, None, None]
    # T−5's rank is still read; the theme board is untouched.
    assert industry["prior_rank_date"] == SESSIONS[-6].isoformat()
    assert section["boards"][gf.THEME]["empty_reason"] is None


def test_a_short_history_leaves_the_longer_windows_without_data(db):
    _market(db)
    section = gf.workbench_flow(db, SESSIONS[7])  # S0..S7: 8 sessions
    assert section["data_date"] == SESSIONS[7].isoformat()
    a = _groups(section, gf.INDUSTRY)["ind_a"]
    assert a["share_change_pp_5"] is not None
    assert a["share_change_pp_10"] is None and a["share_change_pp_20"] is None
    assert a["rs_10d"] is None and a["rs_20d"] is None


def test_no_taiex_session_says_why(db):
    section = gf.workbench_flow(db, T)
    assert section["empty_reason"] == "no_taiex_session"
    assert section["data_date"] is None and section["boards"] == {}


def test_a_date_between_sessions_reads_the_last_one_before_it(db):
    _market(db)
    saturday = SESSIONS[-1] + timedelta(days=5 - SESSIONS[-1].weekday())
    assert gf.workbench_flow(db, saturday)["data_date"] == T.isoformat()
    assert gf.workbench_flow(db, SESSIONS[-2])["data_date"] == SESSIONS[-2].isoformat()


# --- AC-4: the corporate actions read in one query, the same bars --------------------


def _actions(db, ids) -> None:
    """One action of each kind the factor reads, and two the query must leave out."""

    def add(symbol, day, kind, **fields):
        db.add(
            CorporateAction(
                instrument_id=ids[symbol],
                action_date=day,
                action_type=kind,
                source="fixture",
                **fields,
            )
        )

    add("A1", SESSIONS[12], "split", details_json={"price_factor": 0.5})
    add("A2", SESSIONS[15], "dividend", cash_dividend=1.0)  # no reference: fallback
    add("B1", SESSIONS[5], "dividend", cash_dividend=0.5, reference_price=9.5)
    add("B1", date(2026, 10, 1), "dividend", cash_dividend=0.3)  # before the window
    # Before the window with a factor of its own: every bar of X1 moves alike.
    add("X1", date(2026, 10, 2), "split", details_json={"price_factor": 0.8})
    # On T, where A3 has a bar: applied (the query's ``<=``).
    add("A3", T, "split", details_json={"price_factor": 0.5})
    add("B2", T + timedelta(days=3), "split", details_json={"price_factor": 0.5})
    # C1 has no bar on T: its action on T is after its last bar, so not applied.
    add("C1", T, "split", details_json={"price_factor": 0.5})
    db.query(MarketBar).filter(
        MarketBar.instrument_id == ids["C1"], MarketBar.trading_date == T
    ).delete()
    db.commit()


@pytest.mark.parametrize("chunk", [500, 3])
def test_batched_actions_give_the_same_bars_as_one_query_per_stock(
    db, monkeypatch, chunk
):
    """``load_bars(batch_actions=True)`` (the workbench's) against the per-stock
    ``_action_factor_by_bar`` path: every adjusted value equal, in far fewer queries;
    also when the ids are split into several chunks (3: 10 stocks in 4)."""

    from dataclasses import asdict

    from app.candidate_pool import load_bars
    from worker import pipeline

    monkeypatch.setattr(pipeline, "_ACTION_QUERY_BATCH", chunk)

    ids = _market(db)
    _actions(db, ids)
    members = set(ids.values())
    statements: list[str] = []

    def seen(_conn, _cursor, statement, *_args):
        statements.append(statement)

    bind = db.get_bind()
    event.listen(bind, "after_cursor_execute", seen)
    try:
        one_by_one = load_bars(db, members, SESSIONS)
        per_stock = sum("corporate_actions" in s for s in statements)
        statements.clear()
        batched = load_bars(db, members, SESSIONS, batch_actions=True)
        in_batch = sum("corporate_actions" in s for s in statements)
    finally:
        event.remove(bind, "after_cursor_execute", seen)
    assert {i: asdict(b) for i, b in batched.items()} == {
        i: asdict(b) for i, b in one_by_one.items()
    }
    assert (per_stock, in_batch) == (len(members), -(-len(members) // chunk))

    # The actions did move some prices (the comparison is not of raw closes), and
    # those the query leaves out did not.
    def raw(symbol):
        closes = STOCKS[symbol][1]
        return [closes[_phase(k)] for k in range(len(SESSIONS))]

    for symbol in ("A1", "A2", "A3", "B1", "X1"):
        assert one_by_one[ids[symbol]].close != pytest.approx(raw(symbol)), symbol
    assert one_by_one[ids["B2"]].close == pytest.approx(raw("B2"))
    assert one_by_one[ids["C1"]].close == pytest.approx(raw("C1")[:-1] + [None])


def test_the_workbench_reads_the_actions_in_one_query(db):
    """``workbench_flow`` takes the batched path: one corporate_actions query for all
    its members, not one per member."""

    ids = _market(db)
    _actions(db, ids)
    statements: list[str] = []

    def seen(_conn, _cursor, statement, *_args):
        statements.append(statement)

    bind = db.get_bind()
    event.listen(bind, "after_cursor_execute", seen)
    try:
        gf.workbench_flow(db, T)
    finally:
        event.remove(bind, "after_cursor_execute", seen)
    assert sum("corporate_actions" in s for s in statements) == 1


# --- AC-2: the briefing is unchanged ---------------------------------------------------

GOLDEN = (
    Path(__file__).parent / "fixtures" / "briefing_flow" / "compute_before_1709.json"
)


def _briefing_db():
    return Session(_engine(), autoflush=False, expire_on_commit=False)


def _fixed_collected_at(db):
    for row in db.query(MarketSummary):
        row.collected_at = datetime(2026, 12, 16, 8, 0)
    db.commit()


def test_the_briefing_section_is_the_same_json_as_before_the_extraction():
    """``compute`` of test_briefing_flow's fixtures, as the code before #1709 printed it
    (``compute_before_1709.json``, written by that code): with the lists; with A1's
    turnover missing on a prior day and B2's on T; without any history.

    The file was printed by the code before the extraction, not by this one: the
    pre-#1709 module mounted over the image's (``git show
    55010795:backend/worker/briefing_flow.py > old.py``, then ``docker compose run -v
    old.py:/app/backend/worker/briefing_flow.py:ro api python -B dump.py``, where
    dump.py builds the same three databases and prints ``json.dumps`` as below); the
    current code printed the same bytes. Print it again from the current ``compute``
    only when the briefing's output is meant to change."""

    import test_briefing_flow as before
    from worker import briefing_flow as flow

    out = {}
    db = _briefing_db()
    ids = before._market(db)
    before._lists(db, ids)
    _fixed_collected_at(db)
    out["lists"] = flow.compute(db, before.D)
    db = _briefing_db()
    ids = before._market(db)
    for symbol, day in (("A1", before.SESSIONS[2]), ("B2", before.T)):
        for bar in db.query(MarketBar).filter(
            MarketBar.instrument_id == ids[symbol], MarketBar.trading_date == day
        ):
            bar.turnover_status = "unknown"
    db.commit()
    _fixed_collected_at(db)
    out["missing"] = flow.compute(db, before.D)
    out["short"] = flow.compute(_briefing_db(), before.D)
    printed = json.dumps(out, ensure_ascii=False, sort_keys=True, indent=1, default=str)
    # #1734 raised the version only (none of these groups lacks every member's
    # turnover), so the file stays as the pre-#1709 code printed it.
    assert flow.VERSION == "briefing_flow_v2"
    golden = GOLDEN.read_text(encoding="utf-8")
    assert printed + "\n" == golden.replace('"briefing_flow_v1"', '"briefing_flow_v2"')


def test_the_5_session_change_is_the_briefings_number():
    """N = 5 on the site is the message's 占比變化 and 5 日相對強度, same fixture."""

    import test_briefing_flow as before
    from worker import briefing_flow as flow

    db = _briefing_db()
    before._market(db)
    briefing = flow.compute(db, before.D)
    site = gf.workbench_flow(db, before.T)
    assert site["data_date"] == briefing["data_date"]
    for board in gf.BOARDS:
        hot = {g["group_id"]: g for g in briefing["boards"][board]["hot"]}
        rows = _groups(site, board)
        assert hot
        for gid, group in hot.items():
            assert rows[gid]["share_change_pp_5"] == group["share_change_pp"]
            assert rows[gid]["rs_5d"] == group["rs_5d"]
            assert rows[gid]["rs_1d"] == group["rs_1d"]
            assert rows[gid]["trend_5"] == group["trend"]
            assert rows[gid]["rank"] == group["rank"]
            assert rows[gid]["prior_rank"] == group["prior_rank"]
            assert rows[gid]["share_change_pp_10"] is None  # 6 sessions only


# --- AC-3: the endpoint is shared and reads only ---------------------------------------

GROUP_KEYS = {
    "group_id",
    "name",
    "rank",
    "prior_rank",
    "members",
    "with_return",
    "share",
    "share_change_pp_5",
    "share_change_pp_10",
    "share_change_pp_20",
    "rs_1d",
    "rs_5d",
    "rs_10d",
    "rs_20d",
    "breadth",
    "trend_5",
    "trend_10",
    "trend_20",
    "turnover_missing",
    "representatives",
}
STOCK_KEYS = {"instrument_id", "exchange", "symbol", "name", "turnover", "return_1d"}
BOARD_KEYS = {
    "board",
    "label",
    "rank_source",
    "rank_date",
    "prior_rank_date",
    "empty_reason",
    "groups",
    "inflow",
    "outflow",
}
TOP_KEYS = {
    "version",
    "spec",
    "requested_date",
    "data_date",
    "sessions",
    "windows",
    "total_turnover",
    "boards",
    "empty_reason",
    "source",  # stored / computed (#1717)
}


@pytest.fixture
def engine():
    response_cache.install_write_listeners()
    engine = _engine()
    yield engine
    engine.dispose()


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


def _seed(engine) -> None:
    with Session(engine, autoflush=False, expire_on_commit=False) as db:
        _market(db)
        db.add(
            IngestionRun(
                run_type="collect",
                source="official",
                run_date=T,
                status="success",
                records=1,
                data_as_of=T.isoformat(),
            )
        )
        db.commit()


def test_the_route_is_shared():
    assert "/api/workbench/flow" in response_cache.SHARED_ROUTES
    assert response_cache.route_class("/api/workbench/flow") == "shared"


def test_the_answer_has_only_market_fields_and_ignores_holdings_and_watchlist(
    engine, client
):
    _seed(engine)
    plain = client.get("/api/workbench/flow")
    assert plain.status_code == 200, plain.text
    body = plain.json()
    assert set(body) == TOP_KEYS
    assert body["data_date"] == T.isoformat()  # the navbar's data date
    assert body["requested_date"] == T.isoformat()
    for board in body["boards"].values():
        assert set(board) == BOARD_KEYS
        for group in board["groups"]:
            assert set(group) == GROUP_KEYS
            for stock in group["representatives"]:
                assert set(stock) == STOCK_KEYS
    with Session(engine) as db:
        db.add(
            PortfolioPosition(
                instrument_id=db.query(Instrument.id)
                .filter(Instrument.symbol == "A1")
                .scalar(),
                shares=1000,
            )
        )
        for instrument in db.query(Instrument).filter(Instrument.symbol == "B1"):
            instrument.is_watchlisted = True
        db.commit()
    assert client.get("/api/workbench/flow").json() == body


def test_a_given_date_and_a_bad_one(engine, client):
    _seed(engine)
    earlier = client.get(
        "/api/workbench/flow", params={"date": SESSIONS[-2].isoformat()}
    )
    assert earlier.json()["data_date"] == SESSIONS[-2].isoformat()
    assert (
        client.get("/api/workbench/flow", params={"date": "2026-02-30"}).status_code
        == 422
    )


def test_the_get_writes_nothing(engine, client):
    _seed(engine)
    statements: list[str] = []

    def seen(_conn, _cursor, statement, *_args):
        statements.append(statement)

    stamp = response_cache.write_stamp(engine)
    event.listen(engine, "after_cursor_execute", seen)
    try:
        assert client.get("/api/workbench/flow").status_code == 200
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
