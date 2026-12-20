"""#1608 same_pool_compare: the three groups, selection and entry／exit apart.

Hand-computed fixtures: the definitions hash, each group's names, the paired
and the actual views, a level trade and an unfilled one at the engine's
costs, the verdicts, the counts, and the command on a copy (read only, the
production database and a WAL file refused).
"""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import json
import sqlite3
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import (
    AiListPick,
    AiListReading,
    Base,
    CandidatePoolItem,
    CandidatePoolRun,
    Instrument,
    MarketBar,
)
from app.tracking import TrackBar

ROOT = Path(__file__).resolve().parents[2]


def _tool(name: str):
    if name in sys.modules:
        return sys.modules[name]
    path = ROOT / "tools" / "research" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


lib = _tool("evidence_lib")
portfolio = _tool("portfolio_research")
bb = _tool("backtest_baseline")
tool = _tool("same_pool_compare")

BUY = 1.0005 * 1.001425  # slippage and fee on the cash paid
SELL = 0.9995 * (1 - 0.001425 - 0.003)  # slippage, fee and tax off the sale


# --- the definitions ---------------------------------------------------------------


def test_the_definitions_are_locked():
    # A change of any definition is a new VERSION and a new hash (AC-1).
    assert tool.definitions_sha256() == (
        "9fbfbc77e5308bbce2fbb03a4cb063f040ec798cf6ecfd938ff4fbee4d34c510"
    )
    defs = tool.definitions()
    assert defs["top"] == 5 and defs["review_candidates"] == 10
    assert defs["market_tier"] == 5
    assert defs["forward_first"] == "2026-12-28"
    assert defs["reserve_first"] == "2026-11-14"
    assert defs["t_min"] == 2.50 and defs["comparisons"] == 4
    assert defs["drawdown_margin"] == 0.05
    assert defs["min_sessions"] == 60 and defs["min_matured"] == 60
    assert defs["groups"]["ai"]["source_kind"] == "live_push"
    assert defs["groups"]["quant"]["source_kind"] == "historical_sim"
    assert defs["groups"]["review"]["source_kind"] == "live_push"
    assert defs["kinds"]["short"]["main"] == 5 and defs["kinds"]["hold"]["main"] == 20
    assert defs["deadlines_utc"] == {"ai": "00:45:00", "review": "01:00:00"}


def test_the_definitions_hash_holds_what_the_numbers_depend_on(monkeypatch, tmp_path):
    """PR #1688 review 必修 1: the loading, the adjustment, the limits, the
    exclusions, the stored pool's SQL and the imported code are in it."""

    from app import tracking

    before = tool.definitions_sha256()
    er = lib._load("exit_research")
    research = lib.research_report()
    other = tmp_path / research.EXCLUSIONS_PATH.name
    other.write_text("[]\n", encoding="utf-8")
    for module, name, value in (
        (tool, "FORWARD_FIRST", date(2027, 1, 4)),
        (tool, "REVIEW_CANDIDATES", 8),
        (tool, "LOAD_DAYS", 300),
        (tool, "CAPITAL_REDUCTION", False),
        (tool, "RUNS_SQL", tool.RUNS_SQL.replace("evening", "morning")),
        (tool, "ITEMS_SQL", tool.ITEMS_SQL.replace("selected = 1", "1 = 1")),
        (tool, "POOL_RULES", {**tool.POOL_RULES, "same_day": "the first"}),
        (portfolio, "REDUCTION_RULE", "no reduction"),
        (portfolio, "SLIPPAGE", 0.001),
        (portfolio, "VERSION", 2),
        (er, "LIMIT_WIDENED_ON", date(2015, 6, 2)),
        (research, "EXCLUSIONS_PATH", other),
        (bb, "VERSION", 2),
        (bb, "PUSH_UTC", "00:50:00"),
        (tracking, "TRACKING_WINDOW_SESSIONS", 10),
        (tracking, "EXECUTION_SLIPPAGE_BPS", 10.0),
    ):  # fmt: skip
        with monkeypatch.context() as m:
            m.setattr(module, name, value)
            assert tool.definitions_sha256() != before, name
    assert tool.definitions_sha256() == before
    # The code by source: an edit of any imported function changes the hash.
    names = [f"{f.__module__}.{f.__qualname__}" for f in tool.imported_functions()]
    for wanted in (
        "portfolio_research.simulate", "backtest_baseline.reading_status",
        "backtest_baseline.live_push_days", "app.tracking.track_path",
        "app.tracking.settle", "app.ai_list_score.ai_track_levels",
        "evidence_lib.t_stat", "worker.pipeline._tracking_inputs",
        "same_pool_compare.verdict",
    ):  # fmt: skip
        assert wanted in names, wanted
    for function in tool.imported_functions():
        with monkeypatch.context() as m:
            real = tool._source_sha256
            m.setattr(
                tool, "_source_sha256", lambda f, g=function: "x" if f is g else real(f)
            )
            assert tool.definitions_sha256() != before, function.__qualname__
    # The start's memory floor is not a definition.
    with monkeypatch.context() as m:
        m.setattr(bb, "MIN_FREE_GB", 1.0)
        assert tool.definitions_sha256() == before


def test_the_hash_is_the_same_run_as_a_command(monkeypatch):
    """Run as ``python tools/research/same_pool_compare.py`` the tool's own
    functions are ``__main__``'s; the hash must not change with that (the
    #1608 real run wrote 91bde19f… before this was fixed)."""

    before = tool.definitions_sha256()
    own = [f for f in tool.imported_functions() if f.__module__ == tool.__name__]
    assert own
    for function in own:
        monkeypatch.setattr(function, "__module__", "__main__")
    assert tool.definitions_sha256() == before


def test_the_t_threshold_is_the_bonferroni_of_four_comparisons():
    from statistics import NormalDist

    z = NormalDist().inv_cdf(1 - 0.025 / tool.COMPARISONS)
    assert round(z, 3) == 2.498
    assert tool.T_MIN == round(z, 2)


def test_the_costs_are_the_engines():
    assert tool.round_trip_bps() == {
        "fee_and_tax_bps": 58.5,
        "slippage_bps": 10.0,
        "total_bps": 68.5,
    }


# --- each group's names ----------------------------------------------------------------


def test_quant_takes_the_pools_market_signals_in_the_pools_order():
    pool = tool.StoredPool(
        1,
        "candidate_pool_v2",
        "computed",
        # (instrument, rank, tier): tiers 1～4 first in the pool, then tier 5
        [(10, 1, 1), (11, 2, 4), (12, 3, 3)] + [(20 + k, 4 + k, 5) for k in range(12)],
    )
    assert tool.quant_names(pool) == [20, 21, 22, 23, 24]
    assert tool.quant_names(pool, tool.REVIEW_CANDIDATES) == list(range(20, 30))
    assert tool.quant_names(tool.StoredPool(2, "x", "zero", [])) == []


def test_the_review_must_be_done_by_the_scheduler_before_the_open():
    # finished_at is UTC-naive: 08:45 Taipei is 00:45, the 09:00 open 01:00.
    day = "2026-12-29"
    assert (
        tool.review_status("done", True, "scheduler", f"{day} 00:30:00", day) == "done"
    )
    # after the push but before the open: still the review's decision
    assert (
        tool.review_status("done", True, "scheduler", f"{day} 00:50:00", day) == "done"
    )
    assert (
        tool.review_status("done", True, "scheduler", f"{day} 01:05:00", day)
        == "done_after_open"
    )
    assert (
        tool.review_status("done", True, "manual", f"{day} 00:30:00", day)
        == "done_after_open"
    )
    assert tool.review_status("failed", True, "scheduler", None, day) == "failed"
    assert (
        tool.review_status("done", False, "scheduler", f"{day} 00:30:00", day)
        == "done_without_snapshot"
    )


# --- A: the paired and the actual views ----------------------------------------------


def test_the_paired_view_trades_only_the_days_both_decided():
    days = [date(2027, 1, 4) + timedelta(days=k) for k in range(5)]
    panel = SimpleNamespace(
        sessions=days, index_close={d: 100.0 + k for k, d in enumerate(days)}
    )
    market = SimpleNamespace(panel=panel)
    q = portfolio.Quote
    table = {
        (1, 1): q(100, 110, True), (1, 2): q(100, 90, True),
        (2, 1): q(100, 100, True), (2, 2): q(100, 105, True),
    }  # fmt: skip
    quote = lambda iid, s: table.get((iid, s))  # noqa: E731
    list_days = [
        tool.ListDay(days[0], [1, 2], {"quant": [1], "ai": [2], "review": None}, {}),
        tool.ListDay(days[1], [1, 2], {"quant": [1], "ai": None, "review": None}, {}),
    ]
    actual = tool.curves(
        market, quote, {}, list_days, 1, 4, {}, ("quant", "ai"), None, "short"
    )
    paired = tool.curves(
        market, quote, {}, list_days, 1, 4, {}, ("quant", "ai"), ("quant", "ai"),
        "short",
    )  # fmt: skip
    assert actual.kept == days[:2] and paired.kept == days[:1]
    # K = 1, one account, 1/5 of it a name: session 1 buys at 100, sells at 110.
    one = 0.8 + 0.2 * 1.10 * SELL / BUY
    assert actual.variants["quant"].returns[0] == pytest.approx(one - 1)
    # the next list date: 1/5 of the account's cash then, 100 to 90
    two = 0.8 + 0.2 * 0.90 * SELL / BUY
    assert actual.variants["quant"].returns[1] == pytest.approx(two - 1)
    # the AI had no decision on the second list date: cash, as it happened
    assert actual.variants["ai"].returns[1] == 0.0
    # paired: the second list date is left out for both
    assert paired.variants["quant"].returns[1] == 0.0
    assert paired.variants["quant"].returns[0] == pytest.approx(one - 1)
    # the same pool, all of it: both names, equal weight (top None)
    pool_day = 0.5 * 1.10 * SELL / BUY + 0.5 * 1.00 * SELL / BUY
    assert paired.variants["pool"].returns[0] == pytest.approx(pool_day - 1)
    block = tool.block_of(paired, "quant", ["ai"])
    assert block["vs_ai"]["days"] == 2
    assert block["vs_ai"]["daily_mean"] == pytest.approx(
        ((one - 1) - (0.8 + 0.2 * SELL / BUY - 1)) / 2
    )


def test_duplicate_holds_count_a_name_another_account_still_holds():
    P = portfolio.Position
    positions = [
        P(0, 7, 1.0, 1, 3, 0.2, 100, sold=3, how="close"),
        P(1, 7, 1.0, 2, 4, 0.2, 100, sold=4, how="close"),  # 7 held since 1
        P(2, 7, 1.0, 3, 5, 0.2, 100, sold=5, how="close"),  # sold at 3's close
        P(0, 7, 1.0, 6, 8, 0.2, 100, sold=8, how="close"),  # nothing held
        P(1, 8, 1.0, 2, 4, 0.2, 100, sold=4, how="close"),
    ]
    assert tool.duplicate_holds(positions) == 2


def test_the_counts_of_days_without_a_decision_and_short_lists():
    day = date(2027, 1, 4)
    days = [
        tool.ListDay(day, [1], {"ai": None}, {"ai": "failed/done_after_push"}),
        tool.ListDay(day, [1], {"ai": []}, {"ai": "empty"}),
        tool.ListDay(day, [1], {"ai": [1, 2, 3]}, {"ai": "done"},
                     not_in_pool={"ai": 2}),
        tool.ListDay(day, [1], {"ai": [1, 2, 3, 4, 5]}, {"ai": "done"}),
        tool.ListDay(day, [1], {"ai": None}, {"ai": "no_reading"}),
    ]  # fmt: skip
    assert tool.day_counts(days, "ai") == {
        "list_dates": 5,
        "decided": 3,
        "no_decision": {"failed/done_after_push": 1, "no_reading": 1},
        "empty_days": 1,
        "short_days": 1,
        "missing_slots": 2,
        "not_in_pool": 2,
    }


# --- B: entry and exit --------------------------------------------------------------


def bar(day, o, h, low, c):
    return TrackBar(day, o, h, low, c, c, 1000, False, "test", None, 1.0, False, False)


BREAKOUT = {"entry": {"type": "breakout", "low": 100.0, "high": 102.0},
            "stop": 95.0, "target_1": 110.0}  # fmt: skip


def five(rows):
    start = date(2027, 1, 4)
    return [bar(start + timedelta(days=k), *row) for k, row in enumerate(rows)]


def test_a_level_trade_is_repriced_at_the_engines_costs():
    tracked = five(
        [(98, 101, 97, 100), (104, 111, 103, 109), (109, 109, 108, 108),
         (108, 108, 107, 107), (107, 107, 106, 106)]
    )  # fmt: skip
    state, value = tool.level_trade(BREAKOUT, tracked, 5)
    # filled at the breakout 100 on session 1, the target 110 on session 2
    assert state == "filled"
    assert value == pytest.approx(110 * SELL / (100 * BUY) - 1)


def test_a_level_trade_held_to_the_kth_close_sells_there():
    tracked = five(
        [(98, 101, 97, 100), (100, 103, 99, 102), (102, 104, 101, 103),
         (103, 105, 102, 104), (104, 106, 103, 105)]
    )  # fmt: skip
    state, value = tool.level_trade(BREAKOUT, tracked, 5)
    assert state == "filled"
    assert value == pytest.approx(105 * SELL / (100 * BUY) - 1)


def test_an_entry_never_reached_is_unfilled_and_returns_zero():
    tracked = five([(90, 92, 89, 91)] * 5)
    assert tool.level_trade(BREAKOUT, tracked, 5) == ("unfilled", 0.0)
    assert tool.level_trade(BREAKOUT, [], 5) == ("missing_bar", None)
    # fewer stored sessions than K (a suspension without bars): not comparable
    assert tool.level_trade(BREAKOUT, tracked[:3], 5) == ("incomparable", None)


def test_the_entry_exit_effect_is_per_list_date_with_the_unfilled_as_cash():
    d1, d2 = date(2027, 1, 4), date(2027, 1, 5)
    rows = [
        {"list_date": d1, "state": "filled", "levels": 0.05, "unified": 0.02,
         "effect": 0.03},
        {"list_date": d1, "state": "unfilled", "levels": 0.0, "unified": -0.04,
         "effect": 0.04},
        {"list_date": d2, "state": "filled", "levels": -0.02, "unified": 0.01,
         "effect": -0.03},
    ]  # fmt: skip
    block = tool.effect_block(rows, 5)
    assert block["all"]["pairs"] == 3 and block["all"]["list_dates"] == 2
    assert block["all"]["mean"] == pytest.approx((0.035 - 0.03) / 2)
    assert block["filled_only"]["pairs"] == 2
    assert block["filled_only"]["mean"] == pytest.approx(0.0)
    assert block["unfilled"] == 1
    assert block["unfilled_share"] == pytest.approx(1 / 3)


# --- the verdicts ------------------------------------------------------------------


def judged(days=60, mean=0.001, t=3.0, absolute=0.0005, drawdown=-0.10):
    return {"days": days, "daily_mean": absolute, "max_drawdown": drawdown,
            "vs_ai": {"days": days, "daily_mean": mean, "t": t}}  # fmt: skip


def test_the_verdicts():
    ai = {"max_drawdown": -0.08}
    assert tool.verdict(judged(days=59), ai, 60) == tool.INSUFFICIENT
    assert tool.verdict(judged(), ai, 59) == tool.INSUFFICIENT
    assert tool.verdict(judged(), ai, 60) == tool.REPLACE
    # t under 2.50, or a drawdown more than 5 points deeper: side by side
    assert tool.verdict(judged(t=2.49), ai, 60) == tool.SIDE_BY_SIDE
    # 6 points deeper than the AI's −8%: side by side; 4 points: replace
    assert tool.verdict(judged(drawdown=-0.14), ai, 60) == tool.SIDE_BY_SIDE
    assert tool.verdict(judged(drawdown=-0.12), ai, 60) == tool.REPLACE
    # behind the AI, or a negative return net of costs: keep the AI
    assert tool.verdict(judged(mean=-0.0001), ai, 60) == tool.KEEP
    assert tool.verdict(judged(absolute=-0.0001), ai, 60) == tool.KEEP
    assert tool.verdict(judged(mean=0.0), ai, 60) == tool.KEEP


# --- the command on a copy ----------------------------------------------------------


def weekdays(first: date, last: date) -> list[date]:
    out, current = [], first
    while current <= last:
        if current.weekday() < 5:
            out.append(current)
        current += timedelta(days=1)
    return out


# From 2025-10: the list dates have the rebuilt pool's 241 sessions behind them.
SESSIONS = weekdays(date(2025, 10, 1), date(2027, 1, 29))
LIST_DATES = [d for d in SESSIONS if date(2026, 12, 14) <= d <= date(2027, 1, 15)]
NO_POOL = date(2026, 12, 21)
AI_FAILED = date(2026, 12, 22)
STOCKS = range(1, 9)


def utc(day: date, hhmm: str) -> datetime:
    hours, minutes = (int(part) for part in hhmm.split(":"))
    return datetime(day.year, day.month, day.day, hours, minutes)


def next_session(day: date) -> date:
    return SESSIONS[SESSIONS.index(day) + 1]


@pytest.fixture(scope="module")
def copy_db(tmp_path_factory) -> Path:
    """Eight stocks and TAIEX; both pools stored on the list dates but one;
    the champion on every list date but one; the review from the freeze on."""

    path = tmp_path_factory.mktemp("copy") / "stock.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        for iid in STOCKS:
            db.add(Instrument(id=iid, exchange="TWSE", symbol=f"20{iid:02d}",
                              name=f"N{iid}", instrument_type="stock",
                              status="active"))  # fmt: skip
        db.add(Instrument(id=99, exchange="TWSE", symbol="TAIEX", name="加權",
                          instrument_type="index", status="active"))  # fmt: skip
        for at, day in enumerate(SESSIONS):
            for iid in STOCKS:
                # a small saw: ±(at mod 5) × 0.3, up for odd stocks, down for even
                close = 100.0 + iid + (at % 5) * 0.3 * (1 if iid % 2 else -1)
                db.add(MarketBar(instrument_id=iid, trading_date=day, open=close,
                                 high=close * 1.02, low=close * 0.98, close=close,
                                 adj_close=close, volume=6_000_000, source="test",
                                 is_suspended=False))  # fmt: skip
            db.add(MarketBar(instrument_id=99, trading_date=day, open=18000 + at,
                             high=18000 + at, low=18000 + at, close=18000 + at,
                             adj_close=18000 + at, volume=0, source="test",
                             is_suspended=False))  # fmt: skip
        db.flush()
        for day in LIST_DATES:
            if day == NO_POOL:
                continue
            for version in ("short_pool_v1", "candidate_pool_v2"):
                run = CandidatePoolRun(trading_date=day, version=version,
                                       phase="evening", status="computed", cap=40,
                                       computed_at=utc(day, "13:30"))  # fmt: skip
                db.add(run)
                db.flush()
                # stock 1 tier 3 first, then 2..8 tier 5 in order
                for rank, iid in enumerate(STOCKS, start=1):
                    db.add(CandidatePoolItem(run_id=run.id, trading_date=day,
                                             version=version, phase="evening",
                                             instrument_id=iid, rank=rank,
                                             tier=3 if iid == 1 else 5,
                                             selected=True, source_count=1))  # fmt: skip
        for day in LIST_DATES:
            session_day = next_session(day)
            roles = [("champion", [1, 2, 3, 7, 8])]
            if day >= tool.FORWARD_FIRST:
                roles.append(("quant_review", [2, 3, 4, 7]))
            for role, names in roles:
                for kind in ("short", "hold"):
                    failed = role == "champion" and day == AI_FAILED
                    reading = AiListReading(
                        session_date=session_day, list_date=day, role=role,
                        list_kind=kind, sequence=1, trigger="scheduler",
                        prompt_version=f"ai_{kind}_v1", prompt_sha256="x",
                        schema_sha256="x", model_alias="sonnet", pool_phase="evening",
                        cutoff_at=utc(session_day, "00:15"), input_hash="x",
                        input_json={"candidates": [
                            {"exchange": "TWSE", "symbol": f"20{i:02d}"}
                            for i in STOCKS]},
                        status="failed" if failed else "done", checks_json={},
                        attempts=1, attempts_json=[], duration_ms=1, usage_json={},
                        started_at=utc(session_day, "00:21"),
                        finished_at=utc(session_day, "00:30"),
                    )  # fmt: skip
                    db.add(reading)
                    db.flush()
                    if failed:
                        continue
                    for rank, iid in enumerate(names, start=1):
                        price = (
                            db.query(MarketBar)
                            .filter_by(instrument_id=iid, trading_date=day)
                            .one()
                            .close
                        )
                        display = (
                            {"entry": {"type": "pullback", "low": price * 0.99,
                                       "high": price * 1.01},
                             "stop": price * 0.9, "target_1": price * 1.2}
                            if iid != 8 else None
                        )  # fmt: skip
                        db.add(AiListPick(
                            reading_id=reading.id, session_date=session_day,
                            prompt_version=reading.prompt_version, role=role,
                            list_kind=kind, rank=rank, instrument_id=iid,
                            symbol=f"20{iid:02d}", on_rule_list=False,
                            setup="breakout", basis_primary="technical",
                            confidence="medium", levels_json={},
                            display_levels_json=display, valid_sessions=5,
                        ))  # fmt: skip
        db.commit()
    engine.dispose()
    con = sqlite3.connect(path)
    assert con.execute("pragma journal_mode").fetchone()[0] == "delete"
    con.close()
    return path


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_each_group_reads_its_own_decisions_from_the_copy(copy_db):
    con = lib.connect_read_only(copy_db)
    try:
        days, no_pool = tool.list_days(con, "short", SESSIONS, SESSIONS[-1])
    finally:
        con.close()
    by = {item.day: item for item in days}
    assert NO_POOL.isoformat() in no_pool
    assert by[NO_POOL].names["quant"] is None
    assert by[NO_POOL].status["quant"] == "no_pool"
    first = by[LIST_DATES[0]]
    assert first.names["quant"] == [2, 3, 4, 5, 6]
    assert first.names["ai"] == [1, 2, 3, 7, 8]
    assert first.names["review"] is None and first.status["review"] == "no_reading"
    assert first.pool == list(STOCKS)
    assert by[AI_FAILED].names["ai"] is None
    assert by[AI_FAILED].status["ai"] == "failed"
    forward = by[tool.FORWARD_FIRST]
    assert forward.names["review"] == [2, 3, 4, 7]
    assert set(forward.levels["ai"]) == {1, 2, 3, 7, 8}
    assert forward.levels["ai"][8] is None


def test_the_command_writes_the_comparison_and_not_the_database(
    copy_db, tmp_path, monkeypatch, capsys
):
    research = lib._load("backtest_research")
    monkeypatch.setattr(research, "daily_window_problem", lambda now: None)
    monkeypatch.setenv("STOCK_DATA_DIR", str(tmp_path / "production"))
    before = digest(copy_db)
    out = tmp_path / "out"
    code = tool.main(["--db", str(copy_db), "--out", str(out), "--min-free-gb", "0"])
    assert code == 0
    assert digest(copy_db) == before
    tables = json.loads((out / "tables.json").read_text(encoding="utf-8"))
    assert tables["definitions_sha256"] == tool.definitions_sha256()
    assert tables["costs"]["total_bps"] == 68.5
    short = tables["kinds"]["short"]
    assert NO_POOL.isoformat() in short["no_stored_pool"]
    forward = short["periods"]["forward"]
    assert forward["first_list_date"] == tool.FORWARD_FIRST.isoformat()
    before_part = short["periods"]["before"]
    assert before_part["last_list_date"] < tool.FORWARD_FIRST.isoformat()
    main = forward["holds"]["5"]
    pair = main["pairs"]["quant_vs_ai"]
    # far fewer than 60 sessions: never judged on so little
    assert pair["verdict"] == tool.INSUFFICIENT
    assert main["pairs"]["review_vs_ai"]["verdict"] == tool.INSUFFICIENT
    assert main["pairs"]["review_vs_quant"]["judged"] is False
    assert "verdict" not in main["pairs"]["review_vs_quant"]
    # before the freeze: listed, no verdict
    assert before_part["holds"]["5"]["pairs"]["quant_vs_ai"]["verdict"] is None
    # the AI failed one list date: one fewer paired date than the quant's own
    assert before_part["groups"]["ai"]["no_decision"] == {"failed": 1}
    assert before_part["groups"]["review"]["no_decision"] == {
        "no_reading": before_part["list_dates"]
    }
    assert before_part["groups"]["quant"]["no_decision"] == {"no_pool": 1}
    effects = main["entry_exit"]["ai"]
    # stock 8 has no checked levels: no B for it
    assert effects["counts"]["levels_check_failed"] > 0
    assert effects["all"]["pairs"] > 0
    assert set(main["counts"]) == {"ai", "quant", "review"}
    assert "duplicate_holds" in main["counts"]["quant"]
    with (out / "picks.csv").open(encoding="utf-8") as handle:
        picks = list(csv.DictReader(handle))
    assert {row["source_kind"] for row in picks if row["group"] == "quant"} == {
        "historical_sim"
    }
    assert {row["source_kind"] for row in picks if row["group"] != "quant"} == {
        "live_push"
    }
    assert all(row["model_rerun"] == "" for row in picks)
    with (out / "trades.csv").open(encoding="utf-8") as handle:
        trades = list(csv.DictReader(handle))
    assert {row["part"] for row in trades} == {"A", "B"}
    levels = [row for row in trades if row["part"] == "B"]
    assert levels and {row["state"] for row in levels} <= {"filled", "unfilled"}
    opened = [row for row in trades if row["part"] == "A"]
    assert {row["group"] for row in opened} == {"ai", "quant", "review"}
    assert all(row["buy_date"] > row["list_date"] for row in opened)
    # the rebuilt pools are listed: every list date with a stored pool
    overlap = tables["rebuilt_overlap"]
    assert overlap["short"]["list_dates"] == len(LIST_DATES) - 1
    assert overlap["hold"]["list_dates"] == len(LIST_DATES) - 1
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "樣本不足、繼續累積" in summary and "68.5" in summary
    assert (
        json.loads(capsys.readouterr().out.strip().splitlines()[-1])[
            "definitions_sha256"
        ]
        == tool.definitions_sha256()
    )


def test_the_command_refuses_production(copy_db, tmp_path, monkeypatch, capsys):
    research = lib._load("backtest_research")
    monkeypatch.setattr(research, "daily_window_problem", lambda now: None)
    monkeypatch.setenv("STOCK_DATA_DIR", str(copy_db.parent))
    code = tool.main(
        ["--db", str(copy_db), "--out", str(tmp_path / "o"), "--min-free-gb", "0"]
    )
    assert code == 2
    assert "STOCK_DATA_DIR" in json.loads(capsys.readouterr().out)["refused"][0]


def test_a_wal_database_is_not_a_copy(tmp_path, monkeypatch, capsys):
    research = lib._load("backtest_research")
    monkeypatch.setattr(research, "daily_window_problem", lambda now: None)
    monkeypatch.setenv("STOCK_DATA_DIR", str(tmp_path / "production"))
    path = tmp_path / "wal" / "stock.db"
    path.parent.mkdir()
    con = sqlite3.connect(path)
    con.execute("pragma journal_mode=wal")
    con.execute("create table t (x)")
    con.commit()
    con.close()
    assert "WAL" in tool.copy_problem(path)
    code = tool.main(
        ["--db", str(path), "--out", str(tmp_path / "o"), "--min-free-gb", "0"]
    )
    assert code == 2
    assert "WAL" in json.loads(capsys.readouterr().out)["refused"][0]


def test_a_copy_without_the_ai_lists_is_refused(tmp_path):
    path = tmp_path / "plain.db"
    con = sqlite3.connect(path)
    con.execute("create table market_bars (x)")
    con.commit()
    con.close()
    assert tool.copy_problem(path) is None
    assert "ai_list_readings" in tool.table_problem(path)


def run_tool(db: Path, out: Path, monkeypatch) -> dict:
    research = lib._load("backtest_research")
    monkeypatch.setattr(research, "daily_window_problem", lambda now: None)
    monkeypatch.setenv("STOCK_DATA_DIR", str(out.parent / "production"))
    assert tool.main(["--db", str(db), "--out", str(out), "--min-free-gb", "0"]) == 0
    return json.loads((out / "tables.json").read_text(encoding="utf-8"))


def test_the_forward_main_k_without_a_matured_date_is_still_insufficient(
    copy_db, tmp_path, monkeypatch
):
    """PR #1688 review 必修 2: a copy whose last session is before
    FORWARD_FIRST + K still writes both judged pairs, 樣本不足."""

    short = tmp_path / "short" / "stock.db"
    short.parent.mkdir()
    short.write_bytes(copy_db.read_bytes())
    con = sqlite3.connect(short)
    con.execute("delete from market_bars where trading_date > '2026-12-31'")
    con.commit()
    con.close()
    tables = run_tool(short, tmp_path / "out", monkeypatch)
    for kind, main in (("short", "5"), ("hold", "20")):
        entry = tables["kinds"][kind]["periods"]["forward"]["holds"][main]
        assert entry["matured"] is False
        assert set(entry["pairs"]) == {"quant_vs_ai", "review_vs_ai"}
        for pair in entry["pairs"].values():
            assert pair["matured_list_dates"] == 0
            assert pair["verdict"] == tool.INSUFFICIENT
    summary = (tmp_path / "out" / "summary.md").read_text(encoding="utf-8")
    assert "尚無成熟名單日：樣本不足、繼續累積" in summary


def test_a_failed_rebuild_check_keeps_the_comparison(copy_db, tmp_path, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("rebuild")

    monkeypatch.setattr(tool, "rebuilt_overlap", broken)
    tables = run_tool(copy_db, tmp_path / "out", monkeypatch)
    assert tables["rebuilt_overlap"]["status"] == "failed"
    assert "rebuild" in tables["rebuilt_overlap"]["error"]
    assert tables["kinds"]["short"]["periods"]["forward"]["holds"]
    assert (tmp_path / "out" / "trades.csv").exists()
