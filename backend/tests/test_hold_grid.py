"""hold_grid (#1697): both rebuilt pools held 1..20 sessions, stock picking
and the trade apart, on #1604's fixture (test_backtest_baseline.copy_db)."""

from __future__ import annotations

import csv
import importlib.util
import inspect
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

_BASE = Path(__file__).resolve().parent / "test_backtest_baseline.py"
_spec = importlib.util.spec_from_file_location("_hold_grid_base", _BASE)
base = importlib.util.module_from_spec(_spec)
sys.modules["_hold_grid_base"] = base
_spec.loader.exec_module(base)
# #1604's fixture database (four stocks over 262 sessions), reused as is.
copy_db = base.copy_db
SESSIONS, _tool, trading_days = base.SESSIONS, base._tool, base.trading_days

_OWN = {"same_pool_compare", "perf_panel", "hold_grid"} - set(sys.modules)
lib = _tool("evidence_lib")
portfolio = _tool("portfolio_research")
bb = _tool("backtest_baseline")
sp = _tool("same_pool_compare")
pp = _tool("perf_panel")
tool = _tool("hold_grid")
# As test_perf_panel: other files reload portfolio_research; leave none of
# the modules loaded here behind.
for _name in _OWN:
    sys.modules.pop(_name, None)

ROOT = Path(__file__).resolve().parents[2]
# Changing the grid, a metric or any imported function's source changes it:
# a new definition is a new VERSION (as same_pool_compare's).
DEFINITIONS_SHA256 = "3e41f7f809034a51787efd92d4841608fef89d78df718b3695ffc795a166fc30"


def _run(copy_db, tmp_path, monkeypatch, segments=None, extra=()):
    research = lib._load("backtest_research")
    monkeypatch.setattr(research, "daily_window_problem", lambda now: None)
    monkeypatch.setenv("STOCK_DATA_DIR", str(tmp_path / "production"))
    days = trading_days(SESSIONS)
    if segments is not None:
        monkeypatch.setattr(bb, "SEGMENTS", segments(days))
    out = tmp_path / "grid"
    code = tool.main(
        ["--db", str(copy_db), "--out", str(out), "--first", days[240].isoformat(),
         "--min-free-gb", "0", *extra]
    )  # fmt: skip
    assert code == 0
    tables = json.loads((out / "tables.json").read_text(encoding="utf-8"))
    return days, tables, out


def _segments(days):
    # The fixture's own: explore to 245, validation 246..250, used after.
    return (
        bb.Segment("explore", "探索段", None, days[245]),
        bb.Segment("validation", "驗證段", days[246], days[250]),
        bb.Segment("used", "已用段", days[251], None),
    )


# --- the grid on the fixture -------------------------------------------------------------


def test_both_pools_run_every_k_and_keep_list_dates_sold_in_the_segment(
    copy_db, tmp_path, monkeypatch
):
    days, tables, out = _run(copy_db, tmp_path, monkeypatch)
    assert tables["grid"] == [1, 2, 3, 5, 7, 10, 15, 20]
    used = tables["segments"]["used"]  # the fixture is all in 已用段
    assert list(tables["segments"]) == ["used"]
    assert tables["skipped_segments"] == ["validation"]
    for pool in ("short_pool", "candidate_pool"):
        assert list(used["pools"][pool]) == [str(k) for k in tool.GRID]
        for hold in tool.GRID:
            cell = used["pools"][pool][str(hold)]
            assert cell["cost_per_session_bps"] == pytest.approx(68.5 / hold)
            for key in ("top5", "pool"):
                data = cell[key]
                # list dates 240..260, the last session 261: the K-th
                # session of a kept one is at most 261, so 22 − K of them.
                assert data["list_dates"] == 22 - hold
                assert data["first_list_date"] == days[240].isoformat()
                assert data["last_list_date"] == days[261 - hold].isoformat()
                assert data["last_session"] == days[261].isoformat()
                samples = data["samples"]
                assert samples["matured"] == 22 - hold
                assert samples["independent"] == (22 - hold) // hold
                assert samples["immature"] == hold - 1
                assert data["source_kind"] == "historical_sim"
    with (out / "grid.csv").open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 2 * 8 * 2
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert summary.splitlines()[2] == f"**{tool.LABEL}。**"
    assert "平均賺賠比" in summary and tables["definitions_sha256"] in summary


def test_the_validation_segment_is_never_rebuilt_nor_written(
    copy_db, tmp_path, monkeypatch
):
    days, tables, out = _run(copy_db, tmp_path, monkeypatch, _segments)
    iso = [d.isoformat() for d in days]
    assert list(tables["segments"]) == ["explore", "used"]
    explore, used = tables["segments"]["explore"], tables["segments"]["used"]
    assert (explore["first_list_date"], explore["last_list_date"]) == (
        iso[240],
        iso[244],
    )
    assert (used["first_list_date"], used["last_list_date"]) == (iso[251], iso[260])
    assert tables["list_dates"] == 15  # no validation list date was rebuilt
    # explore ends on 245: K = 1..5 keep 240..245−K, longer K none.
    assert list(explore["pools"]["short_pool"]) == ["1", "2", "3", "5"]
    k5 = explore["pools"]["short_pool"]["5"]["top5"]
    assert (k5["list_dates"], k5["last_session"]) == (1, iso[245])
    # used ends on 261: K = 10 keeps 251 only.
    assert list(used["pools"]["candidate_pool"]) == ["1", "2", "3", "5", "7", "10"]
    with (out / "rolling.csv").open(encoding="utf-8") as handle:
        rolling = list(csv.DictReader(handle))
    validation = set(iso[246:251])
    assert not validation & {row["start"] for row in rolling}
    assert not validation & {row["end"] for row in rolling}
    assert {row["segment"] for row in rolling} <= {"explore", "used"}


def test_fills_add_up_and_the_whole_pool_misses_what_the_baseline_counts(
    copy_db, tmp_path, monkeypatch
):
    _, tables, _ = _run(copy_db, tmp_path, monkeypatch)
    used = tables["segments"]["used"]
    for pool, cells in used["pools"].items():
        for hold, cell in cells.items():
            for key in ("top5", "pool"):
                fill = cell[key]["fills"]
                assert fill["due"] == (
                    fill["bought"] + fill["limit_up"] + fill["not_tradable"]
                    + fill["gone_before_buy"]
                )  # fmt: skip
                assert fill["fill_rate"] == pytest.approx(fill["bought"] / fill["due"])
                if key == "pool":  # the whole pool is not de-duplicated
                    assert fill["duplicate_holds"] == 0


def test_the_whole_pool_misses_the_gone_names_the_baseline_counts(
    copy_db, tmp_path, monkeypatch
):
    research = lib._load("backtest_research")
    monkeypatch.setattr(research, "daily_window_problem", lambda now: None)
    days = trading_days(SESSIONS)
    rebuilt = bb.rebuild_range(copy_db, tmp_path, days[240])
    market, end = rebuilt.market, rebuilt.ends["used"]
    regimes_at = bb.regimes_by_day(market.panel)
    ended = bb.last_bars(market.panel, rebuilt.statuses)
    position = {day: k for k, day in enumerate(market.panel.sessions)}
    for pool in tool.POOLS:
        for hold in (1, 5):
            part = bb.baseline(
                market, rebuilt.days, rebuilt.statuses, end, regimes_at,
                holds={pool: (hold,)},
            )  # fmt: skip
            theirs = part["variants"][f"{pool}:K{hold}:pool"]["counts"]
            mine = sum(
                tool.due_names(
                    bb.selected_ids(getattr(item, bb._attr(pool))),
                    position[item.day] + 1, ended, None,
                )[1]
                for item in rebuilt.days
                if position[item.day] + hold <= end
            )  # fmt: skip
            assert mine == theirs.get("gone_before_buy", 0)


def test_the_trade_statistics_count_a_name_s_first_buy_only(
    copy_db, tmp_path, monkeypatch
):
    # Rebuild once and compare one variant with perf_panel.first_only.
    research = lib._load("backtest_research")
    monkeypatch.setattr(research, "daily_window_problem", lambda now: None)
    days = trading_days(SESSIONS)
    rebuilt = bb.rebuild_range(copy_db, tmp_path, days[240])
    end = rebuilt.ends["used"]
    regimes_at = bb.regimes_by_day(rebuilt.market.panel)
    part = bb.baseline(
        rebuilt.market, rebuilt.days, rebuilt.statuses, end, regimes_at,
        holds={"candidate_pool": (10,)},
    )  # fmt: skip
    data = part["variants"]["candidate_pool:K10:top5"]
    positions = data["_positions"]
    assert tool.first_flags(positions) == pp.duplicate_flags(positions)
    sessions = list(rebuilt.market.panel.sessions)
    first = sessions.index(data["_dates"][0])
    variant = bb.Variant(
        "candidate_pool", 10, "top5", data["_returns"],
        [(p.bought - first, bb.trade_return(p)) for p in positions],
    )  # fmt: skip
    marks = {"taiex": data["_taiex"]}
    stats, _, duplicates = tool.variant_block(data, variant, marks, first_only=True)
    theirs = pp.first_only(variant, positions)
    expected = bb.evaluate_block(theirs, list(range(len(data["_dates"]))), marks)
    assert duplicates == sp.duplicate_holds(positions) > 0
    for name in ("trades", "win_rate", "expectancy", "tail_p05", "return"):
        assert stats["all"][name] == pytest.approx(expected[name])
    # The daily returns are as traded: the same curve with and without.
    plain, _, none = tool.variant_block(data, variant, marks, first_only=False)
    assert none == 0 and plain["all"]["return"] == stats["all"]["return"]
    assert plain["all"]["trades"] == len(positions) - sum(
        1 for p in positions if p.proceeds is None
    )


def test_the_baseline_keeps_its_positions_out_of_tables_json(
    copy_db, tmp_path, monkeypatch
):
    *_, out = base.run_segments(copy_db, tmp_path, monkeypatch, [])
    assert "_positions" not in (out / "tables.json").read_text(encoding="utf-8")


# --- the new metrics ---------------------------------------------------------------------


def test_the_payoff_ratio_is_the_mean_gain_over_the_mean_loss():
    # gains 0.04, 0.02 (mean 0.03); losses −0.01, −0.05 (mean −0.03); 0 is neither
    assert tool.payoff_ratio([0.04, -0.01, 0.0, 0.02, -0.05]) == pytest.approx(1.0)
    assert tool.payoff_ratio([0.06, -0.02]) == pytest.approx(3.0)
    assert tool.payoff_ratio([0.01, 0.0]) is None  # no loss: 無
    assert tool.payoff_ratio([-0.01]) is None
    assert tool.payoff_ratio([]) is None


def test_a_gone_name_ahead_of_the_cut_is_due_and_one_behind_it_never_is():
    ended = {2: (9, 10.0), 7: (9, 10.0)}  # last bar on session 9
    names = [1, 2, 3, 4, 5, 6, 7]
    # bought on 10: 2 is gone and skipped, so 6 fills the fifth place; 7 is
    # behind the cut and never reached.
    assert tool.due_names(names, 10, ended, 5) == ([1, 3, 4, 5, 6], 1)
    assert tool.due_names(names, 10, ended, None) == ([1, 3, 4, 5, 6], 2)
    assert tool.due_names(names, 9, ended, 5) == ([1, 2, 3, 4, 5], 0)


def test_fills_count_the_buys_due_made_and_missed():
    positions = [SimpleNamespace(how="close"), SimpleNamespace(how="delayed")]
    counts = {"bought": 2, "limit_up": 1, "not_tradable": 0}
    assert tool.fills(counts, 1, positions, 1) == {
        "due": 4,
        "bought": 2,
        "fill_rate": 0.5,
        "limit_up": 1,
        "not_tradable": 0,
        "gone_before_buy": 1,
        "delayed_sales": 1,
        "duplicate_holds": 1,
    }
    assert tool.fills({}, 0, [], 0)["fill_rate"] is None


def test_the_cost_per_session_is_the_engines_round_trip_over_k():
    assert sp.round_trip_bps()["total_bps"] == pytest.approx(68.5)
    # #1695 修正 3's table, to a tenth of a bp
    assert [tool.cost_per_session(k) for k in tool.GRID] == pytest.approx(
        [68.5, 34.3, 22.8, 13.7, 9.8, 6.9, 4.6, 3.4], abs=0.051
    )


# --- imported, not copied; refused; pinned ---------------------------------------------


def test_the_shared_metrics_are_imported_not_copied():
    source = inspect.getsource(tool)
    for name in (
        "trade_block", "excess_block", "evaluate_block", "duplicate_flags",
        "first_only", "maturity", "rolling", "by_regime", "summarize_rolling",
        "simulate", "rebuild_day", "round_trip_bps", "max_drawdown",
    ):  # fmt: skip
        assert f"def {name}(" not in source, name
    assert tool.bb is bb and tool.pp.duplicate_flags is pp.duplicate_flags


def test_the_command_refuses_production(copy_db, tmp_path, monkeypatch, capsys):
    research = lib._load("backtest_research")
    monkeypatch.setattr(research, "daily_window_problem", lambda now: None)
    monkeypatch.setenv("STOCK_DATA_DIR", str(copy_db.parent))
    code = tool.main(
        ["--db", str(copy_db), "--out", str(tmp_path / "o"), "--min-free-gb", "0"]
    )
    assert code == 2
    assert "refused" in json.loads(capsys.readouterr().out)


def test_there_is_no_validation_switch():
    with pytest.raises(SystemExit):
        tool._parser().parse_args(["--db", "x", "--out", "y", "--include-validation"])


def test_the_definitions_are_pinned():
    assert tool.definitions()["grid"] == [1, 2, 3, 5, 7, 10, 15, 20]
    assert tool.definitions_sha256() == DEFINITIONS_SHA256
