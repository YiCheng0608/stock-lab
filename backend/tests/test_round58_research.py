"""round58_research (#1606, 第五十八輪 BX1～BX4): the control is #1604's
short pool, the four groups change one thing each, and the exploration runs
once through explore_research's gate and ledger.

Every number below is worked by hand from the fixtures (made-up prices and
names)."""

from __future__ import annotations

import csv
import hashlib
import shutil
import importlib.util
import json
import os
import math
import statistics
import sys
from array import array
from datetime import date, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import Base, ChipSnapshot, Instrument, MarketBar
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
bt = _tool("backtest_baseline")
ex = _tool("explore_research")
ms = _tool("mainstream_research")
tool = _tool("round58_research")

DAY0 = date(2025, 3, 3)


# --- fixtures in memory ----------------------------------------------------------------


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


def market_of(items):
    n = max(len(item.dates) for item in items)
    sessions = [DAY0 + timedelta(days=at) for at in range(n)]
    listed = {d: [i.instrument_id for i in items if d in i.position] for d in sessions}
    index = {d: 20000.0 for d in sessions}
    symbols = {i.instrument_id: ("TWSE", f"S{i.instrument_id}", "") for i in items}
    panel = lib.Panel(
        sessions, {i.instrument_id: i for i in items}, listed, index, symbols
    )
    raw = {
        i.instrument_id: (list(i.low), list(i.high), list(i.close), [0] * len(i.dates))
        for i in items
    }
    return portfolio.Market(
        panel, raw, {i.instrument_id: "stock" for i in items}, levels
    )


def member(symbol, group_id):
    return ms.Member("TWSE", "99", group_id, group_id, symbol, False)


def inputs_of(items, snapshots=None, turnover=None):
    market = market_of(items)
    inputs = tool.Inputs(market, ms.build_context(market, snapshots or {}), {})
    for item in items:
        values = (turnover or {}).get(item.instrument_id)
        inputs.turnover[item.instrument_id] = (
            array("d", values)
            if values is not None
            else array("d", [math.nan]) * len(item.dates)
        )
    tool.accumulate(inputs)
    inputs.taiex_days = list(market.panel.sessions)
    return inputs


N = 25  # 20 sessions for the averages, 5 for the chips


def flat(price, n=N):
    return [price] * n


def five_stocks():
    """#1604's fixture (test_backtest_baseline.build_panel) with B's highs
    raised: A 6,000 lots, a red 2× day on T; B 2,000 lots, a red 3× day; C
    7,000 lots, a breakout on T; D 8,000 lots, foreign buying 5 days; E 500
    lots, a red 4× day."""

    a = series(
        1,
        flat(100.0, N - 1) + [104.0],
        opens=flat(100.0),
        highs=flat(110.0),
        volumes=[6_000_000.0] * (N - 1) + [12_000_000.0],
    )
    # B: high 52.5 every day: (52.5 − 50) ÷ 50 = 5% on 19 days, (52.5 − 52) ÷ 50
    # = 1% on T; the mean of the 20 is 4.8%.
    b = series(
        2,
        flat(50.0, N - 1) + [52.0],
        opens=flat(50.0),
        highs=flat(52.5),
        volumes=[2_000_000.0] * (N - 1) + [6_000_000.0],
    )
    c = series(
        3,
        flat(30.0, N - 1) + [33.0],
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
    e = series(
        5,
        flat(10.0, N - 1) + [10.5],
        opens=flat(10.0),
        volumes=[500_000.0] * (N - 1) + [2_000_000.0],
    )
    return [a, b, c, d, e]


def test_s0_is_1604s_short_pool():
    items = five_stocks()
    inputs = inputs_of(items)
    days = list(inputs.panel.sessions)
    product = bt.rebuild_day(inputs.panel, days, N - 1, None)
    mine = tool.rebuild(inputs, N - 1, None, population=False)
    expected = [e.instrument_id for e in product.short if e.selected]
    assert mine.picks["S0"] == expected == [3, 1, 4]
    assert mine.picks["S0_pool"] == expected
    assert mine.sizes["S0"] == product.universe["short_universe"] == 3


def test_bx1_reads_the_mean_official_turnover_of_twenty_sessions():
    items = five_stocks()
    turnover = {
        1: [6e8] * N,
        2: [2e8] * N,  # exactly 2 億: in
        3: [1.99e8] * N,  # under: out
        4: [8e8] * (N - 3) + [math.nan] + [8e8] * 2,  # one day without: out
        5: [3e8] * N,  # 500 lots, but the turnover is enough: in
    }
    inputs = inputs_of(items, turnover=turnover)
    sessions = list(inputs.panel.sessions)
    universe = tool.turnover_universe(inputs, sessions, sessions[-1])
    assert universe == {1: 6e8, 2: 2e8, 5: 3e8}
    day = tool.rebuild(inputs, N - 1, None, population=False)
    # A, B and E each have a red volume day (2×, 3×, 4× ≥ 1.5); E also closes
    # above its 20 highs (10.5 > 10): two sources first, then A and B by
    # |5-day return| (4% each, id order).
    assert day.picks["BX1"] == [5, 1, 2]
    assert day.sources["BX1"][5] == ("breakout20", "volume_up")


def test_bx2_adds_the_wide_ranging_stocks_under_5000_lots():
    items = five_stocks()
    inputs = inputs_of(items)
    sessions = list(inputs.panel.sessions)
    assert tool.mean_amplitude(items[1], sessions) == pytest.approx(0.048)
    assert tool.mean_amplitude(items[3], sessions) == 0.0  # D: high = low
    day = tool.rebuild(inputs, N - 1, None, population=False)
    assert day.supplement == {2}  # E is under 1,000 lots, A／C／D are S0's
    assert day.sizes["BX2"] == 4
    # B joins with its volume_up (4%, after A by id).
    assert day.picks["BX2"] == [3, 1, 2, 4]


def test_mean_amplitude_needs_every_bar_and_the_close_before():
    closes = [100.0] * 21
    wide = series(1, closes, highs=[105.0] * 21, lows=[100.0] * 21)
    narrow = series(2, closes, highs=[103.0] * 21, lows=[100.0] * 21)
    sessions = list(wide.dates)
    assert tool.mean_amplitude(wide, sessions) == pytest.approx(0.05)
    assert tool.mean_amplitude(narrow, sessions) == pytest.approx(0.03)
    assert tool.mean_amplitude(wide, sessions[1:]) is None  # 20 bars, no close before
    del wide.position[sessions[10]]
    assert tool.mean_amplitude(wide, sessions) is None
    lots = {10: 4999.0, 11: 5000.0, 12: 4999.0}
    items = [
        series(10, closes, highs=[105.0] * 21, lows=[100.0] * 21),
        series(11, closes, highs=[105.0] * 21, lows=[100.0] * 21),
        series(12, closes, highs=[103.0] * 21, lows=[100.0] * 21),
    ]
    inputs = inputs_of(items)
    universe, supplement = tool.amplitude_universe(inputs, sessions, lots, {11: 5000.0})
    assert supplement == {10}  # 11 is S0's already, 12 is 3%
    assert universe == {11: 5000.0, 10: 4999.0}


def test_group_momentum_is_the_mean_five_session_return_of_liquid_members():
    n = 6
    x = series(1, [100.0] + [100.0] * 4 + [110.0])  # +10%
    y = series(2, [50.0] * n)  # 0
    z = series(3, [25.0] + [25.0] * 4 + [24.0])  # −4%
    inputs = inputs_of([x, y, z])
    sessions = list(inputs.panel.sessions)
    liquid = {1: 2000.0, 2: 2000.0, 3: 2000.0}
    assert tool.group_momentum(inputs, [1, 2, 3], sessions, liquid) == pytest.approx(
        0.02
    )
    liquid[3] = 999.0  # under 1,000 lots: two members left
    assert tool.group_momentum(inputs, [1, 2, 3], sessions, liquid) is None
    assert tool.group_momentum(inputs, [1, 2, 3], sessions[:5], liquid) is None


def test_group_concentration_is_the_recent_share_over_the_prior_share():
    n = 65
    # X, Y, Z in the group, W outside.  The 60 prior sessions: 1 each and W 7
    # (share 3 ÷ 10); the last 5: 2 each and W 4 (share 6 ÷ 10): 0.6 ÷ 0.3 = 2.
    flows = {
        1: [1.0] * 60 + [2.0] * 5,
        2: [1.0] * 60 + [2.0] * 5,
        3: [1.0] * 60 + [2.0] * 5,
        4: [7.0] * 60 + [4.0] * 5,
    }
    items = [series(i, [10.0] * n) for i in flows]
    inputs = inputs_of(items, turnover=flows)
    assert tool.group_concentration(inputs, [1, 2, 3], n - 1) == pytest.approx(2.0)
    assert tool.group_concentration(inputs, [1, 2], n - 1) is None  # 2 members
    assert tool.group_concentration(inputs, [1, 2, 3], n - 2) is None  # 64 sessions
    # A missing turnover counts 0: Z without its last 5 → 4 ÷ 8 over 0.3.
    for at in range(60, 65):
        inputs.turnover[3][at] = math.nan
    tool.accumulate(inputs)
    assert tool.group_concentration(inputs, [1, 2, 3], n - 1) == pytest.approx(
        0.5 / 0.3
    )


def test_reorder_keeps_the_products_order_for_ties_and_puts_missing_last():
    values = {1: None, 2: 0.1, 3: 0.3, 4: 0.1}
    assert tool.reorder([1, 2, 3, 4], values) == [3, 2, 4, 1]


def test_bx3_and_bx4_reorder_s0_by_the_member_tables_groups():
    items = five_stocks()
    # g1: A (4%), B (4%), D (0%): three members of ≥ 1,000 lots, mean 8／3 %.
    # g2: C and E, two members: no value.
    snapshot = [
        member("S1", "g1"),
        member("S2", "g1"),
        member("S4", "g1"),
        member("S3", "g2"),
        member("S5", "g2"),
    ]
    inputs = inputs_of(items, {DAY0: snapshot})
    day = tool.rebuild(inputs, N - 1, None, population=False)
    assert day.picks["S0"] == [3, 1, 4]
    assert day.picks["BX3"] == [1, 4, 3]  # C has no value: last
    # BX4 needs 65 sessions: no value anywhere, S0's order kept.
    assert day.picks["BX4"] == [3, 1, 4]
    assert day.missing == {"BX3": 1, "BX4": 3}


def test_the_registration_numbers():
    assert tool.ROUND == 58 and tool.ROUND_SIZE == 4 and tool.CUMULATIVE == 104
    assert list(tool.HYPOTHESES) == ["BX1", "BX2", "BX3", "BX4"]
    assert tool.VALIDATION_MIN_T == round(ex.validation_min_t(104), 3) == 3.491
    assert tool.SEGMENTS[tool.EXPLORATION] == (date(2014, 12, 5), date(2019, 12, 31))
    assert tool.SEGMENTS[tool.VALIDATION] == (date(2020, 1, 2), date(2024, 9, 27))
    assert tool.MAIN_HOLD == 5 and tool.HOLDS == (1, 3, 5) and tool.TOP == 5


def test_a_changed_definition_changes_the_hash(monkeypatch):
    before = tool.definitions_sha256()
    monkeypatch.setitem(tool.HYPOTHESES["BX1"], "universe", ["turnover_mean", 20, 3e8])
    assert tool.definitions_sha256() != before


@pytest.mark.parametrize(
    "module,name,value",
    [
        ("tool", "CAPITAL_REDUCTION", False),
        ("tool", "ADJUST_RULE", "another rule"),
        ("er", "LIMIT", 0.2),
        ("er", "LIMIT_BEFORE_WIDENING", 0.05),
        ("er", "LIMIT_WIDENED_ON", "2015-06-02"),
        ("pr", "REDUCTION_RULE", "another factor"),
    ],
)
def test_the_adjustment_and_the_limits_are_in_the_hash(
    monkeypatch, module, name, value
):
    """#1627 review 6: what tradable_picks, exit_quote and load_market read."""

    owner = {"tool": tool, "er": tool.er, "pr": tool.pr}[module]
    before = tool.definitions_sha256()
    monkeypatch.setattr(owner, name, value)
    assert tool.definitions_sha256() != before


def test_the_bar_exclusions_are_in_the_hash(monkeypatch, tmp_path):
    research = lib.research_report()
    before = tool.definitions_sha256()
    other = tmp_path / research.EXCLUSIONS_PATH.name
    other.write_bytes(research.EXCLUSIONS_PATH.read_bytes() + b"\n")
    monkeypatch.setattr(research, "EXCLUSIONS_PATH", other)
    assert tool.definitions_sha256() != before


# --- the command on a database ----------------------------------------------------------


def trading_days(count):
    days, current = [], date(2024, 1, 2)
    while len(days) < count:
        if current.weekday() < 5:
            days.append(current)
        current += timedelta(days=1)
    return days


SESSIONS = 262


@pytest.fixture(scope="module")
def copy_db(tmp_path_factory) -> Path:
    """Four stocks over 262 sessions with official turnovers; the research
    marker beside the DB."""

    folder = tmp_path_factory.mktemp("research")
    path = folder / "stock.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    days = trading_days(SESSIONS)
    with Session(engine) as db:
        for instrument_id, kind, symbol in (
            (1, "stock", "9001"),
            (2, "stock", "9002"),
            (3, "stock", "9003"),
            (4, "stock", "9004"),
            (9, "index", "TAIEX"),
        ):
            db.add(
                Instrument(
                    id=instrument_id,
                    exchange="TWSE",
                    symbol=symbol,
                    name=f"N{instrument_id}",
                    instrument_type=kind,
                    status="active",
                )
            )
        for at, current in enumerate(days):
            for instrument_id, price, volume in (
                (1, 100.0 + (at % 7), 6_000_000 + (at % 3) * 4_000_000),
                (2, 50.0 + (at % 5), 1_500_000 + (at % 4) * 1_000_000),
                (3, 20.0 + (at % 4), 6_000_000 + (at % 2) * 6_000_000),
                (4, 80.0 - (at % 3), 9_000_000),
                (9, 18000.0 + at * 5, 0),
            ):
                db.add(
                    MarketBar(
                        instrument_id=instrument_id,
                        trading_date=current,
                        open=price - 0.5,
                        high=price + 2,
                        low=price - 1,
                        close=price,
                        adj_close=price,
                        volume=volume,
                        source="test",
                        is_suspended=False,
                        turnover=price * volume,
                        turnover_status="available",
                    )
                )
            for instrument_id in (1, 3, 4):
                db.add(
                    ChipSnapshot(
                        instrument_id=instrument_id,
                        trading_date=current,
                        foreign_buy=100_000 * instrument_id,
                        trust_buy=0,
                        dealer_buy=0,
                        source="test",
                    )
                )
        db.commit()
    engine.dispose()
    (folder / ex.MARKER_NAME).write_text(json.dumps({"purpose": ex.MARKER_PURPOSE}))
    return path


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def fixture_segments(monkeypatch, tmp_path):
    research = lib._load("backtest_research")
    monkeypatch.setattr(research, "daily_window_problem", lambda now: None)
    monkeypatch.setenv("STOCK_DATA_DIR", str(tmp_path / "production"))
    # the public ledger has the real BX1～BX4 (#1606); the tests use their own
    monkeypatch.setattr(ex, "REPO_LEDGER", tmp_path / "repo-ledger.json")
    days = trading_days(SESSIONS)
    monkeypatch.setattr(
        tool,
        "SEGMENTS",
        {
            tool.EXPLORATION: (days[240], days[250]),
            tool.VALIDATION: (days[251], days[258]),
            tool.USED: (days[259], days[261]),
        },
    )
    monkeypatch.setitem(ex.MIN_SEGMENT_DAYS, ex.EXPLORATION, 1)
    monkeypatch.setitem(ex.MIN_SEGMENT_DAYS, ex.VALIDATION, 1)
    monkeypatch.setattr(ex, "delisted_count", lambda db, a, b: 1)
    monkeypatch.setattr(ms, "members_problems", lambda path: [])
    snapshot = [member("9001", "g1"), member("9002", "g1"), member("9004", "g1")]
    monkeypatch.setattr(ms, "read_members", lambda path, end: {days[0]: snapshot})
    return days


def test_the_exploration_runs_once_and_judges_against_s0(
    copy_db, tmp_path, fixture_segments, capsys
):
    days = fixture_segments
    before = digest(copy_db)
    out = tmp_path / "explore"
    argv = [
        "--db",
        str(copy_db),
        "--out",
        str(out),
        "--segment",
        "exploration",
        "--hypotheses",
        "BX1,BX2,BX3,BX4",
        "--min-free-gb",
        "0",
    ]
    assert tool.main(argv) == 0
    assert digest(copy_db) == before
    report = json.loads((out / "explore.json").read_text(encoding="utf-8"))
    assert report["segment"] == "exploration" and report["design"] == "1606"
    assert report["definitions_sha256"] == tool.definitions_sha256()
    assert report["source_kind"] == "historical_sim"
    assert report["first_list_date"] == days[240].isoformat()
    # T+1 must stay in the segment: the last list date is 249.
    assert report["last_list_date"] == days[249].isoformat()
    k5 = report["holds"]["5"]
    # K = 5 keeps the list dates 240..245 (245 + 5 = 250).
    assert k5["list_dates"] == 6 and k5["last_session"] == days[250].isoformat()
    # The verdict reads the excess over S0's curve, from the equity file.

    with (out / "equity.csv").open(encoding="utf-8") as handle:
        rows = [r for r in csv.DictReader(handle) if r["hold"] == "5"]
    differs = []
    for name in tool.HYPOTHESES:
        diffs = [float(r[name]) - float(r["S0"]) for r in rows]
        differs.append(any(d != 0 for d in diffs))
        row = report["hypotheses"][name]
        assert row["excess_s0"]["mean"] == pytest.approx(statistics.fmean(diffs))
        absolute = statistics.fmean(float(r[name]) for r in rows)
        assert row["absolute"] == pytest.approx(absolute)
        assert row["verdict"] == ex.explore_judge(
            "exploration", row["days"], True, row["excess_s0"], row["absolute"], 2.0
        )
    entries = ex.read_ledger(copy_db.parent / ex.LEDGER_NAME)
    assert [e["hypothesis"] for e in entries if e["tool"] == "round58_research"] == [
        "BX1",
        "BX2",
        "BX3",
        "BX4",
    ]
    # The fixture is not degenerate: some group's curve is not S0's.
    assert any(differs)
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "第五十八輪" in summary and "3.491" in summary
    # The first line is the hash the public comment quotes.
    sha = digest(out / "explore.json")
    assert summary.splitlines()[0] == f"explore.json 的 sha256：`{sha}`"
    capsys.readouterr()
    # Once per tool version.
    assert tool.main(argv[:3] + [str(tmp_path / "again")] + argv[4:]) == 2
    assert "runs once" in capsys.readouterr().out


def test_coverage_only_counts_sizes_and_writes_no_ledger(
    copy_db, tmp_path, fixture_segments
):
    ledger = copy_db.parent / ex.LEDGER_NAME
    before = ledger.read_text(encoding="utf-8") if ledger.exists() else None
    out = tmp_path / "coverage"
    assert (
        tool.main(
            [
                "--db",
                str(copy_db),
                "--out",
                str(out),
                "--segment",
                "exploration",
                "--coverage-only",
                "--min-free-gb",
                "0",
            ]
        )
        == 0
    )
    body = json.loads((out / "coverage.json").read_text(encoding="utf-8"))
    assert body["coverage_only"] is True and body["list_dates"] == 10
    year = body["coverage"]["2024"]
    assert year["mean_S0"] == pytest.approx(3.0)  # 1, 3 and 4 have ≥ 5,000 lots
    assert not (out / "explore.json").exists()
    assert (ledger.read_text(encoding="utf-8") if ledger.exists() else None) == before


def test_the_command_refuses_without_the_member_table_or_the_gate(
    copy_db, tmp_path, monkeypatch, capsys
):
    research = lib._load("backtest_research")
    monkeypatch.setattr(research, "daily_window_problem", lambda now: None)
    monkeypatch.setenv("STOCK_DATA_DIR", str(tmp_path / "production"))
    base = ["--db", str(copy_db), "--out", str(tmp_path / "o"), "--min-free-gb", "0"]
    assert tool.main([*base, "--segment", "exploration", "--hypotheses", "BX1"]) == 2
    assert "member table" in capsys.readouterr().out
    monkeypatch.setattr(ms, "members_problems", lambda path: [])
    assert tool.main([*base, "--segment", "exploration"]) == 2
    assert "--hypotheses" in capsys.readouterr().out
    assert tool.main([*base, "--segment", "validation"]) == 2
    assert "--exploration-report" in capsys.readouterr().out


def test_the_registration_section_states_the_tools_numbers():
    text = (ROOT / "docs" / "spec" / "evidence.md").read_text(encoding="utf-8")
    start = text.index("### 第五十八輪：BX1～BX4")
    section = text[start : text.index("### 文獻異象清單對照", start)]
    assert "本輪 4 個、累計 104 個" in section
    assert f"t ≥ {tool.VALIDATION_MIN_T}" in section
    assert "平均 ≥ **2 億元**" in section and tool.MIN_TURNOVER == 2e8
    assert "1,000～未滿 5,000 張" in section and tool.SUPPLEMENT_LOTS == (
        1000.0,
        5000.0,
    )
    assert "≥ **4%**" in section and tool.MIN_AMPLITUDE == 0.04
    assert "5 日等權報酬" in section and tool.MOMENTUM_SESSIONS == 5
    assert "近 5 個交易日 ÷ 再往前 60 個交易日" in section
    assert (tool.CONCENTRATION_RECENT, tool.CONCENTRATION_PRIOR) == (5, 60)
    assert "不足 3 檔" in section and tool.MIN_GROUP_MEMBERS == 3
    assert "第五十八輪起累計 104 個，驗證段門檻 t ≥ 3.491" in text


def test_the_boundaries_of_the_decision_are_in():
    """Exactly 4% (20 float additions of 0.04, rounded first) and exactly
    1,000 lots are in the supplement (#1627 review 4)."""

    closes = [100.0] * 21
    item = series(10, closes, highs=[104.0] * 21, lows=[100.0] * 21)
    sessions = list(item.dates)
    raw = tool.mean_amplitude(item, sessions)
    assert raw == pytest.approx(0.04)
    assert round(raw, tool.AMPLITUDE_DIGITS) == 0.04
    inputs = inputs_of([item])
    _universe, supplement = tool.amplitude_universe(inputs, sessions, {10: 1000.0}, {})
    assert supplement == {10}
    _universe, supplement = tool.amplitude_universe(inputs, sessions, {10: 999.0}, {})
    assert supplement == set()


def test_the_candidate_pools_settings_are_in_the_hash(monkeypatch):
    from dataclasses import replace

    from app import candidate_pool as cp

    before = tool.definitions_sha256()
    monkeypatch.setattr(
        cp, "DEFAULT_CONFIG", replace(cp.DEFAULT_CONFIG, min_average_lots=800.0)
    )
    assert tool.definitions_sha256() != before


def test_bx4_lists_the_bars_without_a_turnover():
    n = 65
    flows = {i: [1.0] * n for i in (1, 2, 3)}
    flows[3][-1] = math.nan
    items = [series(i, [10.0] * n) for i in flows]
    inputs = inputs_of(items, turnover=flows)
    assert tool.concentration_gaps(inputs, [1, 2, 3], n - 1) == (195, 1)
    # left out of the sums: (1 + 1 + 0 + ...) over the market's same bars
    assert tool.group_concentration(inputs, [1, 2, 3], n - 1) == pytest.approx(1.0)


# --- the validation: once, after a published exploration report -----------------------

URL = "https://github.com/YiCheng0608/stock-lab/issues/1606#issuecomment-1"


def fresh(copy_db, tmp_path, name="db"):
    folder = tmp_path / name
    folder.mkdir()
    shutil.copy(copy_db, folder / "stock.db")
    shutil.copy(copy_db.parent / ex.MARKER_NAME, folder / ex.MARKER_NAME)
    return folder / "stock.db"


APP_PATHS = ("STOCK_DB_PATH", "STOCK_DATA_DIR", "STOCK_RAW_DIR")


def one_process(run):
    """``main`` points the app's paths at the copy (``load_actions``); a second
    call in the same process must start from the test's paths."""

    saved = {key: os.environ.get(key) for key in APP_PATHS}
    try:
        return run()
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def explore_first_only(db, out, monkeypatch):
    """The exploration with only BX1 passed (the first call of the judge)."""

    real = ex.explore_judge
    calls = []

    def judge(stage, *args, **kwargs):
        calls.append(stage)
        verdict = real(stage, *args, **kwargs)
        if stage == ex.EXPLORATION:
            return ex.EXPLORATION_PASSED if len(calls) == 1 else ex.EXPLORATION_FAILED
        return verdict

    monkeypatch.setattr(ex, "explore_judge", judge)
    argv = ["--db", str(db), "--out", str(out), "--segment", "exploration",
            "--hypotheses", "BX1,BX2,BX3,BX4", "--min-free-gb", "0"]  # fmt: skip
    assert one_process(lambda: tool.main(argv)) == 0
    monkeypatch.setattr(ex, "explore_judge", real)
    report = json.loads((out / "explore.json").read_text(encoding="utf-8"))
    assert [
        n
        for n, r in report["hypotheses"].items()
        if r["verdict"] == ex.EXPLORATION_PASSED
    ] == ["BX1"]
    return out / "explore.json"


def validate(db, out, report, sha=None, url=URL):
    return one_process(lambda: tool.main(["--db", str(db), "--out", str(out), "--segment", "validation",
                      "--exploration-report", str(report),
                      "--exploration-sha256", sha or digest(report),
                      "--exploration-url", url, "--min-free-gb", "0"]))  # fmt: skip


def test_the_validation_runs_the_passed_ones_once_with_3_491(
    copy_db, tmp_path, fixture_segments, monkeypatch, capsys
):
    db = fresh(copy_db, tmp_path)
    report = explore_first_only(db, tmp_path / "explore", monkeypatch)
    started = []
    real_write = ex.write_ledger

    def spy(path, entries):
        started.append(
            [e["status"] for e in entries if e.get("segment") == "validation"]
        )
        real_write(path, entries)

    monkeypatch.setattr(ex, "write_ledger", spy)
    assert validate(db, tmp_path / "validation", report) == 0
    assert started[0] == ["started"]  # written before the data
    entries = [
        (e["hypothesis"], e["tool"], e["status"])
        for e in ex.read_ledger(db.parent / ex.LEDGER_NAME)
        if e["segment"] == "validation"
    ]
    assert entries == [("BX1", "round58_research", "finished")]
    result = json.loads(
        (tmp_path / "validation" / "explore.json").read_text(encoding="utf-8")
    )
    assert list(result["hypotheses"]) == ["BX1"]
    assert result["min_t"] == 3.491 and result["hypotheses"]["BX1"]["min_t"] == 3.491
    assert result["read_until"] == fixture_segments[258].isoformat()
    capsys.readouterr()
    assert validate(db, tmp_path / "validation-2", report) == 2
    assert "the validation runs once" in capsys.readouterr().out
    assert not (tmp_path / "validation-2").exists()


@pytest.mark.parametrize(
    "verdict,used",
    [(ex.PASSED, True), (ex.FORWARD_WATCH, True), (ex.VALIDATION_FAILED, False)],
)
def test_the_used_segment_is_listed_only_after_a_pass_or_a_forward_watch(
    copy_db, tmp_path, fixture_segments, monkeypatch, verdict, used
):
    db = fresh(copy_db, tmp_path)
    report = explore_first_only(db, tmp_path / "explore", monkeypatch)
    real = ex.explore_judge
    monkeypatch.setattr(
        ex, "explore_judge",
        lambda stage, *a, **k: verdict if stage == ex.VALIDATION else real(stage, *a, **k),
    )  # fmt: skip
    out = tmp_path / "validation"
    assert validate(db, out, report) == 0
    assert (out / "used" / "explore.json").exists() is used
    if used:
        listed = json.loads((out / "used" / "explore.json").read_text(encoding="utf-8"))
        assert (
            listed["segment"] == "used"
            and listed["hypotheses"]["BX1"]["verdict"] is None
        )


def test_another_tools_exploration_report_is_refused(
    copy_db, tmp_path, fixture_segments, monkeypatch, capsys
):
    db = fresh(copy_db, tmp_path)
    report = explore_first_only(db, tmp_path / "explore", monkeypatch)
    other = json.loads(report.read_text(encoding="utf-8"))
    other["design"] = "1592"
    forged = tmp_path / "other.json"
    forged.write_text(json.dumps(other), encoding="utf-8")
    capsys.readouterr()
    assert validate(db, tmp_path / "v", forged) == 2
    assert "not an exploration report of this tool" in capsys.readouterr().out
    assert not (tmp_path / "v").exists()


def test_an_unwritable_ledger_refuses_both_segments_before_anything_is_read(
    copy_db, tmp_path, fixture_segments, monkeypatch, capsys
):
    db = fresh(copy_db, tmp_path)
    report = explore_first_only(db, tmp_path / "explore", monkeypatch)
    problem = "x/explore-ledger.json is not writable"
    monkeypatch.setattr(ex, "ledger_write_problem", lambda db: problem)

    def no_load(*args, **kwargs):
        raise AssertionError("read before the refusal")

    monkeypatch.setattr(tool, "load", no_load)
    capsys.readouterr()
    out = tmp_path / "again"
    assert tool.main(["--db", str(db), "--out", str(out), "--segment", "exploration",
                      "--hypotheses", "BX2", "--min-free-gb", "0"]) == 2  # fmt: skip
    assert problem in capsys.readouterr().out and not out.exists()
    assert validate(db, tmp_path / "v", report) == 2
    assert problem in capsys.readouterr().out and not (tmp_path / "v").exists()
