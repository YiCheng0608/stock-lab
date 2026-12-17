"""backtest_baseline (#1604): the inventory, the three source kinds, the rebuilt
pools and the baseline's costs, delistings, limits and overlapping holds.

Every number below is worked by hand from the fixture."""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import json
import math
import sqlite3
import sys
from array import array
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import candidate_pool as cp
from app import short_pool as sp
from app.models import (
    Base,
    ChipSnapshot,
    Event,
    Instrument,
    MarketBar,
)
from app.strategies import levels

ROOT = Path(__file__).resolve().parents[2]


def _tool(name: str):
    path = ROOT / "tools" / "research" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


lib = _tool("evidence_lib")
portfolio = _tool("portfolio_research")
tool = _tool("backtest_baseline")

BUY = 1.0005 * 1.001425  # slippage and fee on the cash paid
SELL = 0.9995 * (1 - 0.001425 - 0.003)  # slippage, fee and tax off the sale
DAY0 = date(2025, 3, 3)


# --- the three source kinds ------------------------------------------------------


def live_db(rows) -> sqlite3.Connection:
    con = sqlite3.connect(":memory:")
    con.execute(
        "create table ai_list_readings (id integer primary key, list_kind text, "
        "list_date text, session_date text, sequence integer, status text, "
        "prompt_version text, llm_model text, input_json text)"
    )
    con.execute(
        "create table ai_list_picks (id integer primary key, reading_id integer)"
    )
    for row in rows:
        con.execute(
            "insert into ai_list_readings values (?, ?, ?, ?, ?, ?, 'v1', 'm', ?)", row
        )
    con.execute("insert into ai_list_picks (reading_id) values (2), (2), (4)")
    return con


def test_the_three_source_kinds_are_named_once():
    assert tool.SOURCE_KINDS == {
        "live_push": "真實推送",
        "historical_sim": "歷史模擬",
        "model_rerun": "新模型重跑",
    }


def test_a_day_without_a_stored_snapshot_has_no_ai_decision():
    con = live_db(
        [
            # 12-01: failed, then done with its snapshot
            (1, "hold", "2026-12-01", "2026-12-02", 1, "failed", None),
            (2, "hold", "2026-12-01", "2026-12-02", 2, "done", "{}"),
            # 12-02: done but no snapshot stored
            (3, "hold", "2026-12-02", "2026-12-03", 1, "done", None),
            # 12-02 short: done with a snapshot
            (4, "short", "2026-12-02", "2026-12-03", 1, "done", "{}"),
            # 12-03: rejected only
            (5, "short", "2026-12-03", "2026-12-04", 1, "rejected", "{}"),
        ]
    )
    live = tool.live_push_days(con)
    assert tool.ai_decision(live, "hold", "2026-12-01")["id"] == 2
    assert tool.ai_decision(live, "hold", "2026-12-01")["picks"] == 2
    assert tool.ai_decision(live, "hold", "2026-12-02") is None
    assert tool.ai_decision(live, "short", "2026-12-02")["id"] == 4
    assert tool.ai_decision(live, "short", "2026-12-03") is None
    # 12-04 has a rebuilt pool and nothing stored: no AI decision is made up.
    assert tool.ai_decision(live, "hold", "2026-12-04") is None
    days = ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"]
    rebuilt = {day: {"short_pool", "candidate_pool"} for day in days}
    rows = {
        (r["list_date"], r["list_kind"]): r
        for r in tool.source_rows(days, live, rebuilt)
    }
    assert rows[("2026-12-01", "hold")]["live_push"] == 2
    assert rows[("2026-12-02", "hold")]["live_push"] == ""
    assert rows[("2026-12-02", "hold")]["live_push_status"] == "done_without_snapshot"
    assert rows[("2026-12-03", "short")]["live_push"] == ""
    assert rows[("2026-12-03", "short")]["live_push_status"] == "rejected"
    assert rows[("2026-12-04", "hold")]["live_push"] == ""
    assert rows[("2026-12-04", "hold")]["live_push_status"] == "no_reading"
    assert all(row["historical_sim"] for row in rows.values())
    assert all(row["model_rerun"] == "" for row in rows.values())


def test_a_database_without_ai_lists_has_no_live_push():
    con = sqlite3.connect(":memory:")
    assert tool.live_push_days(con) == {}


# --- the engine: costs, delistings, limits and overlap -----------------------------


def quotes(table):
    return lambda instrument_id, s: table.get((instrument_id, s))


class FakeMarket:
    def __init__(self, table):
        self.table = table

    def quote(self, instrument_id, s):
        return self.table.get((instrument_id, s))


def q(o, c, **extra):
    return portfolio.Quote(o, c, True, **extra)


def test_a_trade_is_net_of_slippage_fee_and_tax():
    table = {(1, 1): q(100, 100), (1, 2): q(100, 110)}
    result = portfolio.simulate({1: [1]}, quotes(table), 1, 2, hold=2, top=1)
    (position,) = result.positions
    # 0.5 of the capital (2 accounts) at 100 + costs, sold at 110 less costs.
    assert tool.trade_return(position) == pytest.approx(110 * SELL / (100 * BUY) - 1)
    assert tool.trade_return(position) == pytest.approx(0.092481, abs=1e-6)


def test_a_delisted_stock_is_held_at_its_last_close_and_sold_there_when_due():
    # Stock 7's last bar is session 2 (close 50); held for 5 sessions from 1:
    # sessions 3 and 4 value it at 50, session 5 sells it at 50 less costs.
    table = {(7, 1): q(60, 55), (7, 2): q(55, 50)}
    ended = {7: (2, 50.0)}
    quote = tool.exit_quote(FakeMarket(table), ended)
    counts = Counter()
    picks = tool.tradable_picks({1: [7], 3: [7]}, ended, counts)
    assert picks == {1: [7], 3: []} and counts["gone_before_buy"] == 1
    result = portfolio.simulate(picks, quote, 1, 6, hold=5, top=1)
    (position,) = result.positions
    assert position.how == "close" and position.sold == 5
    units = 0.2 / (60 * BUY)
    assert result.equity[2] == pytest.approx(0.8 + units * 50)
    assert position.proceeds == pytest.approx(units * 50 * SELL)
    assert tool.trade_return(position) == pytest.approx(50 * SELL / (60 * BUY) - 1)


def test_last_bars_lists_only_the_gone_stocks_that_stop_early():
    items = [
        series(1, [10.0, 11.0, 12.0]),
        series(2, [20.0, 21.0]),  # delisted: stops at session 1
        series(3, [30.0, 31.0]),  # active, also stops: not a delisting
        series(4, [40.0, 41.0, 42.0]),  # delisted on the last session: still there
    ]
    panel = panel_of(items)
    statuses = {1: "active", 2: "delisted", 3: "active", 4: "transferred"}
    assert tool.last_bars(panel, statuses) == {2: (1, 21.0)}


def test_a_limit_up_lock_is_not_bought_and_a_limit_down_lock_waits():
    # Previous close 100: limit up 110, limit down 90.
    item = series(
        1,
        [100.0, 110.0, 100.0, 90.0, 88.0],
        opens=[100.0, 110.0, 100.0, 90.0, 88.0],
        highs=[100.0, 110.0, 101.0, 90.0, 89.0],
        lows=[100.0, 110.0, 99.0, 90.0, 87.0],
    )
    m = market_of([item])
    assert m.quote(1, 1).locked_up and m.quote(1, 3).locked_down
    counts = Counter()
    picks = tool.tradable_picks({1: [1], 2: [1]}, {}, counts)
    result = portfolio.simulate(picks, tool.exit_quote(m, {}), 1, 4, hold=2, top=1)
    assert result.counts["limit_up"] == 1 and result.counts["bought"] == 1
    (position,) = result.positions
    # Bought session 2 at 100, due session 3 locked at 90: sold session 4's open.
    assert position.how == "delayed" and position.sold == 4
    assert tool.trade_return(position) == pytest.approx(88 * SELL / (100 * BUY) - 1)


def test_overlapping_holds_are_one_curve_not_independent_trades():
    # A new name every session, each held 3 sessions: 3 accounts of 1/3.
    table = {}
    for s in range(1, 7):
        for name in range(1, 7):
            table[(name, s)] = q(100, 100)
    table[(3, 4)] = q(100, 130)  # bought session 3, up on session 4
    table[(3, 5)] = q(130, 130)  # and sold at 130 on session 5
    picks = {s: [s] for s in range(1, 5)}
    result = portfolio.simulate(picks, quotes(table), 1, 6, hold=3, top=1)
    assert result.bought[:4] == pytest.approx(
        [1 / 3, 1 / 3, 1 / 3, 1 / 3 * 100 * SELL / (100 * BUY)]
    )
    returns = portfolio.daily_returns(result.equity)
    variant = tool.Variant(
        "short_pool",
        3,
        "top5",
        returns,
        [(p.bought - 1, tool.trade_return(p)) for p in result.positions],
    )
    flat = [0.0] * len(returns)
    block = tool.evaluate_block(variant, list(range(len(returns))), {"pool": flat})
    # 4 trades over 6 days: the t is the daily curve's, the win rate the trades'.
    assert block["trades"] == 4
    assert block["win_rate"] == pytest.approx(1 / 4)
    assert block["vs_pool"]["days"] == 6
    growth = math.prod(1 + r for r in returns) - 1
    assert block["vs_pool"]["excess"] == pytest.approx(growth)
    assert block["vs_pool"]["t"] == pytest.approx(lib.t_stat(returns))


def test_trade_block_tail_and_expectancy():
    values = [0.1, -0.05, 0.02, -0.2, 0.03]
    block = tool.trade_block(values)
    assert block["win_rate"] == pytest.approx(3 / 5)
    assert block["expectancy"] == pytest.approx(-0.02)
    # p05 of 5 values: -0.2 + (−0.05 − −0.2) × 0.2 = −0.17
    assert block["tail_p05"] == pytest.approx(-0.17)
    assert block["tail_mean"] == pytest.approx(-0.2)
    assert block["worst"] == -0.2
    assert tool.trade_block([]) == {"trades": 0}


def test_rolling_windows_end_every_step_and_on_the_last_day():
    assert tool.window_ends(130, 60) == [59, 79, 99, 119, 129]
    assert tool.window_ends(120, 120) == [119]
    assert tool.window_ends(59, 60) == []


def test_the_regime_is_taiex_against_its_moving_averages():
    rising = [100.0 + k for k in range(60)]
    falling = [200.0 - k for k in range(60)]
    assert tool.regime_of(rising) == "bull"
    assert tool.regime_of(falling) == "bear"
    # Up 40 sessions then down 20: close below MA60 but MA20 above it.
    mixed = [100.0 + k for k in range(40)] + [139.0 - 2 * k for k in range(20)]
    assert tool.regime_of(mixed) == "range"
    assert tool.regime_of(rising[:59]) == "unknown"


# --- the rebuilt pools ---------------------------------------------------------------


def series(
    instrument_id,
    closes,
    *,
    opens=None,
    highs=None,
    lows=None,
    volumes=None,
    foreign=None,
):
    item = lib.Series(instrument_id)
    n = len(closes)
    opens = opens or closes
    highs = highs or closes
    lows = lows or closes
    volumes = volumes or [1_000_000.0] * n
    item.suspended.append(0)
    for at in range(n):
        day = DAY0 + timedelta(days=at)
        item.position[day] = at
        item.dates.append(day)
        item.session.append(at)
        item.open.append(opens[at])
        item.high.append(highs[at])
        item.low.append(lows[at])
        item.close.append(closes[at])
        item.volume.append(volumes[at])
        item.scale.append(1.0)
        item.suspended.append(item.suspended[-1])
    item.chips = {name: array("d", [math.nan]) * n for name in lib.CHIP_FIELDS}
    for at, value in enumerate(foreign or []):
        if value is not None:
            item.chips["foreign_buy"][at] = value
    return item


def panel_of(items, length=None):
    n = length or max(len(item.dates) for item in items)
    sessions = [DAY0 + timedelta(days=at) for at in range(n)]
    listed = {
        day: [item.instrument_id for item in items if day in item.position]
        for day in sessions
    }
    index = {day: 20000.0 for day in sessions}
    symbols = {
        item.instrument_id: ("TWSE", f"S{item.instrument_id}", "") for item in items
    }
    return lib.Panel(
        sessions, {item.instrument_id: item for item in items}, listed, index, symbols
    )


def market_of(items):
    panel = panel_of(items)
    raw = {
        item.instrument_id: (
            list(item.low),
            list(item.high),
            list(item.close),
            [0] * len(item.dates),
        )
        for item in items
    }
    return portfolio.Market(
        panel, raw, {item.instrument_id: "stock" for item in items}, levels
    )


N = 25  # sessions: 20 for the averages, 5 for the chips


def flat(price, n=N):
    return [price] * n


def build_panel():
    """A: 6,000 lots, a red 2× volume day on T (short volume_up, not the
    candidate's 2.5×); B: 2,000 lots, a red 3× day (candidate volume, outside the
    short universe); C: 7,000 lots, closes above its 20 highs on T (breakout20 and
    near_high_240 needs 200 bars: no); D: 8,000 lots, foreign buying 5 days
    (chips both); E: 500 lots (illiquid, a red 4× day: nowhere)."""

    a_vol = [6_000_000.0] * (N - 1) + [12_000_000.0]
    a = series(
        1,
        flat(100.0, N - 1) + [104.0],
        opens=flat(100.0),
        highs=flat(110.0),
        volumes=a_vol,
    )
    b_vol = [2_000_000.0] * (N - 1) + [6_000_000.0]
    b = series(2, flat(50.0, N - 1) + [52.0], opens=flat(50.0), volumes=b_vol)
    c_closes = flat(30.0, N - 1) + [33.0]
    c = series(
        3,
        c_closes,
        opens=flat(33.0),
        highs=flat(31.0, N - 1) + [33.0],
        volumes=flat(7_000_000.0),
    )
    d = series(
        4,
        flat(80.0),
        volumes=flat(8_000_000.0),
        foreign=[None] * (N - 5) + [400_000.0] * 5,
    )
    e_vol = [500_000.0] * (N - 1) + [2_000_000.0]
    e = series(5, flat(10.0, N - 1) + [10.5], opens=flat(10.0), volumes=e_vol)
    return panel_of([a, b, c, d, e])


def test_the_rebuilt_pools_run_the_products_rules_on_every_listed_stock():
    panel = build_panel()
    days = list(panel.sessions)
    day = tool.rebuild_day(panel, days, N - 1, None)
    assert day.universe == {"liquid": 4, "short_universe": 3}
    short = {e.instrument_id: e for e in day.short if e.selected}
    assert set(short) == {1, 3, 4}
    assert set(short[1].hits) == {"volume_up"}
    assert set(short[3].hits) == {"breakout20"}
    assert set(short[4].hits) == {"chips_top20"}
    # Tier 5, one source each: |5-day return| orders them (C 10%, A 4%, D 0%).
    assert [e.instrument_id for e in day.short if e.selected] == [3, 1, 4]
    assert [short[i].rank for i in (3, 1, 4)] == [1, 2, 3]
    # D's 5-day ratio: 2,000,000 net buy over 20 × 8,000,000 volume.
    assert short[4].hits["chips_top20"].value[
        "institutional_ratio_5d"
    ] == pytest.approx(0.0125)
    cand = {e.instrument_id: e for e in day.candidate if e.selected}
    # B volume (3×), A limit? no (+4%); C gap? open 33 over 30 = +10% and low 30… (see below)
    assert set(cand[2].hits) == {"volume"}
    assert set(cand[4].hits) == {"chips"}
    assert 1 not in cand  # 2× is under the candidate's 2.5
    assert 5 not in cand and 5 not in short  # illiquid
    assert set(cand[3].hits) == {"limit", "gap"}  # +10% and an unfilled gap up
    assert cand[3].rank == 1  # two sources first
    assert day.regime == "unknown"  # 25 closes


def test_a_stock_delisted_since_stays_in_the_history():
    """The product's liquidity reads today's ``status = 'active'``; the rebuild
    reads what was listed that day (``liquid_of`` has no status)."""

    panel = build_panel()
    liquid = tool.liquid_of(panel, panel.sessions, 20, 1000.0)
    assert set(liquid) == {1, 2, 3, 4}
    assert liquid[4] == pytest.approx(8000.0)


def test_a_missing_bar_leaves_the_stock_out_of_the_average():
    panel = build_panel()
    item = panel.series[4]
    gap_day = panel.sessions[N - 3]
    del item.position[gap_day]
    assert 4 not in tool.liquid_of(panel, panel.sessions, 20, 1000.0)


def test_the_chips_need_a_foreign_value_on_each_of_the_five_days():
    panel = build_panel()
    panel.series[4].chips["foreign_buy"][N - 2] = math.nan
    sessions = panel.sessions
    bars = {4: tool.bars_of(panel.series[4], sessions)}
    assert tool.ratios_of(panel, [4], sessions, bars, cp.DEFAULT_CONFIG) == {}


# --- the database parts: MOPS, revenues and the command -------------------------------


def trading_days(count: int) -> list[date]:
    days, current = [], date(2024, 1, 2)
    while len(days) < count:
        if current.weekday() < 5:
            days.append(current)
        current += timedelta(days=1)
    return days


SESSIONS = 262
STAMP = "2025-01-01 00:00:00"


@pytest.fixture(scope="module")
def copy_db(tmp_path_factory) -> Path:
    """Four stocks over 262 sessions; stock 3 delisted on session 255. On the
    last list dates: stock 1 has a material information event with a 1.5× day,
    stock 2 a revenue +40% YoY; stock 1 has a done AI hold list on one day."""

    path = tmp_path_factory.mktemp("copy") / "stock.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    days = trading_days(SESSIONS)
    with Session(engine) as db:
        for instrument_id, kind, symbol, status in (
            (1, "stock", "1101", "active"),
            (2, "stock", "1102", "active"),
            (3, "stock", "1103", "delisted"),
            (4, "stock", "1104", "active"),
            (9, "index", "TAIEX", "active"),
        ):
            db.add(
                Instrument(
                    id=instrument_id,
                    exchange="TWSE",
                    symbol=symbol,
                    name=f"N{instrument_id}",
                    instrument_type=kind,
                    status=status,
                )
            )
        for at, current in enumerate(days):
            for instrument_id, price, volume in (
                (1, 100.0 + (at % 7), 3_000_000),
                (2, 50.0 + at * 0.1, 2_000_000),
                (3, 20.0, 6_000_000),
                (4, 80.0 - (at % 3), 9_000_000),
                (9, 18000.0 + at * 5, 0),
            ):
                if instrument_id == 3 and at > 255:
                    continue
                if instrument_id == 1 and at == SESSIONS - 4:
                    volume = 5_000_000  # 1.67× and red: the MOPS event counts
                db.add(
                    MarketBar(
                        instrument_id=instrument_id,
                        trading_date=current,
                        open=price - 0.5,
                        high=price + 1,
                        low=price - 1,
                        close=price,
                        adj_close=price,
                        volume=volume,
                        source="test",
                        is_suspended=False,
                    )
                )
            for instrument_id in (3, 4):
                if at < SESSIONS - 30 or (instrument_id == 3 and at > 255):
                    continue
                db.add(
                    ChipSnapshot(
                        instrument_id=instrument_id,
                        trading_date=current,
                        foreign_buy=100_000,
                        trust_buy=0,
                        dealer_buy=0,
                        source="test",
                    )
                )
        db.add(
            Event(
                instrument_id=1,
                event_date=days[SESSIONS - 4],
                event_type="material_information",
                title="重大訊息",
                source="test",
            )
        )
        db.commit()
    con = sqlite3.connect(path)
    # monthly_revenues needs a raw payload id; the fixture has no raw files.
    con.execute(
        "insert into monthly_revenues (instrument_id, revenue_month, revenue, "
        "prior_year_revenue, yoy, announcement_date, source, raw_payload_id, data_json, "
        "data_as_of, collected_at) values (2, '2024-12-01', 140.0, 100.0, 40.0, ?, "
        "'test', 1, '{}', ?, ?)",
        (days[SESSIONS - 5].isoformat(), days[SESSIONS - 5].isoformat(), STAMP),
    )
    con.execute(
        "insert into ai_list_readings (session_date, list_date, role, sequence, trigger, "
        "prompt_version, prompt_sha256, schema_sha256, model_alias, pool_phase, cutoff_at, "
        "input_hash, input_json, status, checks_json, attempts, attempts_json, duration_ms, "
        "usage_json, list_kind, started_at, finished_at) values (?, ?, 'champion', 1, "
        "'schedule', 'ai_hold_v1', 'x', 'x', 'sonnet', 'evening', ?, 'x', '{}', 'done', "
        "'{}', 1, '[]', 1, '{}', 'hold', ?, ?)",
        (
            days[SESSIONS - 3].isoformat(),
            days[SESSIONS - 4].isoformat(),
            STAMP,
            STAMP,
            STAMP,
        ),
    )
    con.commit()
    con.close()
    engine.dispose()
    return path


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_mops_and_revenues_come_from_the_database_as_of_the_day(copy_db):
    portfolio_market = portfolio.load_market(
        copy_db, date(2023, 1, 1), copy_db.parent / "raw"
    )
    panel = portfolio_market.panel
    days = [d for d in panel.sessions if d in panel.index_close]
    session, engine = tool.orm_session(copy_db)
    try:
        on_event = tool.rebuild_day(panel, days, SESSIONS - 4, session)
        before = tool.rebuild_day(panel, days, SESSIONS - 5, session)
        listed = tool.rebuild_day(panel, days, 250, session)
    finally:
        session.close()
        engine.dispose()
    cand = {e.instrument_id: e for e in on_event.candidate}
    assert "mops_event" in cand[1].hits
    assert cand[1].hits["mops_event"].value["volume_ratio"] == pytest.approx(5 / 3)
    assert "revenue" in cand[2].hits  # announced the session before, within 5
    assert cand[2].hits["revenue"].value["rule"] == "yoy_threshold"
    assert 1 not in {
        e.instrument_id for e in before.candidate if "mops_event" in e.hits
    }
    # The delisted stock 3 (6,000 lots) is in the short universe while listed
    # (session 250) and out of it after its last bar (session 255).
    assert on_event.universe["short_universe"] == 1  # 4
    assert listed.universe["short_universe"] == 2  # 3 and 4


def test_the_command_writes_the_baseline_and_not_the_database(
    copy_db, tmp_path, monkeypatch, capsys
):
    research = lib._load("backtest_research")
    monkeypatch.setattr(research, "daily_window_problem", lambda now: None)
    monkeypatch.setenv("STOCK_DATA_DIR", str(tmp_path / "production"))
    days = trading_days(SESSIONS)
    before = digest(copy_db)
    out = tmp_path / "out"
    code = tool.main(
        [
            "--db", str(copy_db),
            "--out", str(out),
            "--first", days[240].isoformat(),
            "--min-free-gb", "0",
        ]
    )  # fmt: skip
    assert code == 0
    assert digest(copy_db) == before
    tables = json.loads((out / "tables.json").read_text(encoding="utf-8"))
    assert tables["source_kind"] == "historical_sim"
    assert tables["first_list_date"] == days[240].isoformat()
    assert tables["last_list_date"] == days[-2].isoformat()
    assert set(tables["variants"]) == {
        f"{pool}:K{hold}:{key}"
        for pool, holds in tool.HOLDS.items()
        for hold in holds
        for key in ("top5", "pool")
    }
    assert all(
        v["source_kind"] == "historical_sim" for v in tables["variants"].values()
    )
    assert tables["live_push"] == {"short": 0, "hold": 1}
    with (out / "sources.csv").open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    by = {(row["list_date"], row["list_kind"]): row for row in rows}
    assert by[(days[SESSIONS - 4].isoformat(), "hold")]["live_push"] != ""
    assert by[(days[SESSIONS - 5].isoformat(), "hold")]["live_push"] == ""
    assert (
        by[(days[SESSIONS - 5].isoformat(), "hold")]["live_push_status"] == "no_reading"
    )
    assert all(row["historical_sim"] == "True" for row in rows)
    with (out / "picks.csv").open(encoding="utf-8") as handle:
        picks = list(csv.DictReader(handle))
    assert picks and all(row["source_kind"] == "historical_sim" for row in picks)
    # The delisted stock is picked while listed and never after its last bar.
    last = days[255].isoformat()
    assert any(row["symbol"] == "1103" for row in picks)
    assert all(row["list_date"] <= last for row in picks if row["symbol"] == "1103")
    with (out / "rolling.csv").open(encoding="utf-8") as handle:
        rolling = list(csv.DictReader(handle))
    assert {row["source_kind"] for row in rolling} <= {"historical_sim"}
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "歷史模擬" in summary and "沒有重建的來源" in summary
    assert (
        json.loads(capsys.readouterr().out.strip().splitlines()[-1])["list_dates"] == 21
    )


def test_the_command_refuses_production(copy_db, tmp_path, monkeypatch, capsys):
    research = lib._load("backtest_research")
    monkeypatch.setattr(research, "daily_window_problem", lambda now: None)
    monkeypatch.setenv("STOCK_DATA_DIR", str(copy_db.parent))
    code = tool.main(
        ["--db", str(copy_db), "--out", str(tmp_path / "o"), "--min-free-gb", "0"]
    )
    assert code == 2
    assert "refused" in json.loads(capsys.readouterr().out)


def test_the_inventory_counts_ranges_gaps_and_delistings(
    copy_db, tmp_path, monkeypatch
):
    research = lib._load("backtest_research")
    monkeypatch.setattr(research, "daily_window_problem", lambda now: None)
    monkeypatch.setenv("STOCK_DATA_DIR", str(tmp_path / "production"))
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "notify-20261201.log").write_text("x", encoding="utf-8")
    out = tmp_path / "inv"
    code = tool.main(
        [
            "--db", str(copy_db), "--out", str(out), "--inventory", "fixture",
            "--notify-logs", str(logs), "--min-free-gb", "0",
        ]
    )  # fmt: skip
    assert code == 0
    result = json.loads((out / "inventory.json").read_text(encoding="utf-8"))
    items = {item["key"]: item for item in result["items"]}
    days = trading_days(SESSIONS)
    assert items["taiex"]["first"] == days[0].isoformat()
    assert items["taiex"]["gap_sessions"] == 0
    bars = items["bars_twse"]
    assert bars["rows"] == 4 * SESSIONS - (SESSIONS - 256)
    assert bars["gap_sessions"] == 0 and bars["gone"] == {"delisted": 1}
    chips = items["chips_twse"]
    assert (
        chips["first"] == days[SESSIONS - 30].isoformat() and chips["gap_sessions"] == 0
    )
    assert items["chips_tpex"]["status"] == "empty"
    assert items["mops_events"]["rows"] == 1
    assert items["ai_hold"]["rows"] == 1 and items["ai_short"]["status"] == "empty"
    assert result["notify_logs"]["files"] == 1
    text = (out / "inventory.md").read_text(encoding="utf-8")
    assert "`bars_twse`" in text and "delisted 1" in text


def test_the_doc_lists_every_inventory_item_and_source():
    doc = (ROOT / "docs" / "spec" / "backtest_data.md").read_text(encoding="utf-8")
    for item in tool.INVENTORY:
        assert f"`{item.key}`" in doc, item.key
    for source in tool.NOT_REBUILT:
        assert f"`{source}`" in doc, source
    for key, label in tool.SOURCE_KINDS.items():
        assert f"`{key}`" in doc and label in doc
    assert set(tool.SHORT_KEPT) <= set(sp.SHORT_SOURCES)
    assert set(tool.CANDIDATE_KEPT) <= set(cp.SOURCES)
    assert set(tool.SHORT_KEPT) | {"hot_theme", "theme_rising", "morning_news"} == set(
        sp.SHORT_SOURCES
    )
    assert set(tool.CANDIDATE_KEPT) | set(tool.NOT_REBUILT) == set(cp.SOURCES)
