"""simple_baselines (#1917): the two fixed rules choose with what T's close
knows, on in-memory panels."""

from __future__ import annotations

import importlib.util
import random
import statistics
import sys
from datetime import timedelta
from pathlib import Path

import pytest

_BASE = Path(__file__).resolve().parent / "test_backtest_baseline.py"
_spec = importlib.util.spec_from_file_location("_simple_base", _BASE)
base = importlib.util.module_from_spec(_spec)
sys.modules["_simple_base"] = base
_spec.loader.exec_module(base)
_tool, series, market_of = base._tool, base.series, base.market_of

pr = _tool("portfolio_research")
mb = _tool("momentum_baseline")
tool = _tool("simple_baselines")

T = 80
DAY = base.DAY0


def stock(name, move=0.0, swing=0.01, n=T + 10, volume=6_000_000.0):
    """Swings by ``swing`` every session but the last five to T, which end
    ``move`` away from where they began."""

    closes = [100.0 * (1 + swing * (k % 2)) for k in range(n)]
    closes[T] = closes[T - 5] * (1 + move)
    return series(name, closes, volumes=[volume] * n)


def suspend(item, at):
    for later in range(at + 1, len(item.suspended)):
        item.suspended[later] += 1


def ranked(items, at=T):
    panel = market_of(items).panel
    days = list(panel.sessions)
    panel.index_close.update({day: 1000.0 for day in days})
    return tool.rules_day(panel, days, at)


def test_the_lowest_first_and_each_pool_its_own_floor():
    items = [
        stock(1, move=-0.02, swing=0.03),
        stock(2, move=-0.05, swing=0.02),
        stock(3, move=-0.09, swing=0.001, volume=2_000_000.0),
        stock(4, move=-0.30, swing=0.0, volume=900_000.0),  # in neither pool
    ]
    names, counts = ranked(items)
    assert names["reversal"] == {"short_pool": [2, 1], "candidate_pool": [3, 2, 1]}
    assert names["low_vol"]["short_pool"] == [2, 1]
    assert counts["reversal"]["short_pool"]["universe"] == 2
    assert counts["low_vol"]["candidate_pool"]["days_under_top"] == 1


def test_the_values_are_the_formulas():
    item = stock(1, move=-0.04, swing=0.02)
    assert tool.reversal_5(item, T) == pytest.approx(-0.04)
    closes = item.close[T - 60 : T + 1]
    returns = [b / a - 1 for a, b in zip(closes, closes[1:])]
    assert tool.low_vol(item, T) == pytest.approx(statistics.stdev(returns))


def test_nothing_after_t_moves_t_s_lists():
    rng = random.Random(3)
    items = [stock(n, move=-n / 100, swing=n / 500) for n in range(1, 9)]
    # Just under the short pool's floor: T+1's volume would put it in.
    items.append(stock(9, move=-0.3, swing=0.0, volume=4_900_000.0))
    before = ranked(items)
    for item in items:
        for at in range(T + 1, len(item.dates)):
            item.close[at] = item.open[at] = rng.uniform(1, 500)
            item.volume[at] = 9e9
        suspend(item, T + 1)
    assert ranked(items) == before
    items[0].close[T] = 50.0  # a bar both do read
    after = ranked(items)[0]
    assert all(after[rule] != before[0][rule] for rule in tool.RULES)


def test_a_tie_is_broken_by_the_neutral_hash_and_counted():
    names, counts = ranked([stock(n, move=-0.05) for n in range(1, 8)])
    day = DAY + timedelta(days=T)
    expected = sorted(range(1, 8), key=lambda n: pr.tie_break(day, n))
    for rule in tool.RULES:
        assert names[rule]["short_pool"] == expected
        assert counts[rule]["short_pool"]["days_tied_at_the_cut"] == 1


def test_the_suspended_the_short_and_the_missing_are_counted_not_ranked():
    halted, base_halted, hole, gone = (stock(n, move=-0.1) for n in (1, 2, 3, 4))
    suspend(halted, T)
    suspend(base_halted, T - 5)
    hole.close[T - 30] = float("nan")
    gone.close[T] = float("nan")
    names, counts = ranked([halted, base_halted, hole, gone, stock(5)])
    assert sorted(names["reversal"]["short_pool"]) == [3, 5]
    assert names["low_vol"]["short_pool"] == [5]
    reversal, low_vol = (counts[r]["short_pool"] for r in tool.RULES)
    assert reversal["suspended_or_no_close"] == low_vol["suspended_or_no_close"] == 2
    assert (reversal["missing_in_window"], low_vol["missing_in_window"]) == (1, 2)
    # The 61st bar is the first the volatility ranks: index 60, not 59.
    for at, short in ((59, 1), (60, 0)):
        found = ranked([stock(1)], at)[1]["low_vol"]["short_pool"]
        assert found["short_history"] == short


def test_the_inventory_counts_shared_names():
    def rows(*tops):
        days = [f"2015-01-0{5 + k}" for k in range(len(tops))]
        return mb.days_of([[d, t, t] for d, t in zip(days, tops)], "explore")

    lists = {
        "list": rows([1, 2, 3, 4, 5, 9], [1, 2, 3, 4, 5]),
        "momentum": rows([6, 7], [6, 7]),
        "reversal": rows([5, 9, 6], [10, 11]),
        "low_vol": rows([5, 20], [5, 20]),
    }
    coverage = {r: {p: {"list_dates": 2} for p in tool.POOLS} for r in tool.RULES}
    found = tool.inventory(lists, coverage)["short_pool"]
    # The 6th of the pool is in the pool, not in its top 5.
    assert found["reversal"]["with"]["list"] == {"mean_names": 0.5, "none_share": 0.5}
    assert found["reversal"]["with"]["pool"]["mean_names"] == 1.0
    assert found["low_vol"]["stays_next_day"] == 2.0
    assert found["reversal"]["distinct_names"] == 5
