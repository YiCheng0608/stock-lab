"""trade_timing (#1909): the four legs, the paired difference and the
conclusions fixed beforehand, on in-memory panels and #1604's fixture."""

from __future__ import annotations

import importlib.util
import json
import random
import sys
from collections import Counter
from pathlib import Path

import pytest

_BASE = Path(__file__).resolve().parent / "test_momentum_baseline.py"
_spec = importlib.util.spec_from_file_location("_timing_base", _BASE)
base = importlib.util.module_from_spec(_spec)
sys.modules["_timing_base"] = base
_spec.loader.exec_module(base)
copy_db, allowed = base.copy_db, base.allowed
bb, ec, hg, pr = base.bb, base.ec, base.hg, base.pr
tool = base._tool("trade_timing")
_entry_spec = importlib.util.spec_from_file_location(
    "_timing_entry", _BASE.with_name("test_entry_compare.py")
)
entry = importlib.util.module_from_spec(_entry_spec)
sys.modules["_timing_entry"] = entry
_entry_spec.loader.exec_module(entry)

DEFINITIONS_SHA256 = "57d5fd44bae8c3ca6647a9fb9b6abb6def7c205557f49e0b361af2d3b4c3db85"
T, BUY, SELL = entry.T, entry.BUY, entry.SELL
K = 5
QUIET = (100, 102, 98, 100)
FIRST = (101, 105, 100, 104)  # T+1: opens at 101, closes at 104
DOWN = (90, 90, 90, 90)  # locked at the limit down from 100


def prices_of(*items):
    market = entry.market_of(list(items))
    return tool.Prices(market, {}), len(market.panel.sessions) - 1


def value(item, method, end=None):
    prices, last = prices_of(item)
    return tool.trade_of(prices, 1, T, K, last if end is None else end, method)


def path(*tail, first=FIRST):
    """T+1, three quiet days, then ``tail`` from the K-th session on."""

    return entry.after(first, QUIET, QUIET, QUIET, *tail)


# --- the four legs -----------------------------------------------------------------------


def test_each_method_is_the_baseline_less_or_plus_one_stretch():
    item = path((100, 111, 99, 108), (109, 112, 107, 110))
    net = {m: value(item, m).value for m in tool.METHODS}
    legs = {"base": (101, 108), "a": (104, 108), "b": (101, 109), "c": (104, 109)}
    for method, (buy, sale) in legs.items():
        assert net[method] == pytest.approx(sale * SELL / (buy * BUY) - 1)
    # What was taken off or put on, exactly: T+1's day, the last night.
    assert (1 + net["base"]) / (1 + net["a"]) == pytest.approx(104 / 101)
    assert (1 + net["b"]) / (1 + net["base"]) == pytest.approx(109 / 108)
    assert (1 + net["c"]) / (1 + net["b"]) == pytest.approx(101 / 104)


def test_a_close_at_the_limit_up_is_not_a_buy():
    tail = ((108, 109, 107, 108), (109, 110, 108, 109))
    touched = path(*tail, first=(103, 110, 102, 110))
    assert value(touched, "base").buy.price == 103
    for method in ("a", "c"):
        got = value(touched, method)
        assert (got.buy.how, got.sale, got.value) == ("limit_up_close", None, 0.0)
    # A tick below the limit is bought; locked all day, nobody buys.
    below = path(*tail, first=(103, 110, 102, 109.5))
    assert value(below, "a").buy.price == 109.5
    locked = path(*tail, first=(110, 110, 110, 110))
    assert {value(locked, m).buy.how for m in tool.METHODS} == {"limit_up"}


def test_a_next_open_that_cannot_be_sold_waits():
    # Locked at the limit down on K+1: sold at K+2's open, 85.
    locked = path(QUIET, DOWN, (85, 88, 82, 86), QUIET)
    for method in ("b", "c"):
        got = value(locked, method).sale
        assert (got.session, got.price, got.how) == (T + K + 2, 85, "delayed")
    assert value(locked, "base").sale.how == "close"
    halted = entry.after(
        FIRST, QUIET, QUIET, QUIET, QUIET, QUIET, QUIET, (97, 99, 96, 98),
        suspended=(6, 7),
    )  # fmt: skip
    got = value(halted, "b").sale
    assert (got.session, got.price, got.how) == (T + 8, 97, "delayed")


def test_a_baseline_delayed_to_the_next_open_is_the_same_sale():
    item = path(DOWN, (85, 88, 82, 86), QUIET)
    assert value(item, "base").sale.how == "delayed"
    assert value(item, "base").value == value(item, "b").value


def test_a_sale_past_the_segment_is_unsold_and_not_a_zero():
    item = path(QUIET, DOWN, (85, 88, 82, 86))
    got = value(item, "b", end=T + K + 1)
    assert got.sale.how == "unsold" and got.value is None


def test_an_ex_date_on_the_last_night_is_on_the_adjusted_prices():
    # Raw 108 → 98 with 10 paid out: the adjusted bars before it are × 0.9.
    item = path((90, 100, 89, 97.2), (98, 99, 97, 98), first=(90.9, 94.5, 90, 93.6))
    prices, last = prices_of(item)
    low, high, close, halted = prices.market.raw[1]
    for at in range(T + K + 1):
        low[at], high[at], close[at] = (v[at] / 0.9 for v in (low, high, close))
    assert prices.rebased(1, T + K, T + K + 1)
    assert not prices.rebased(1, T + K - 1, T + K)
    base_ = tool.trade_of(prices, 1, T, K, last, "base")
    after = tool.trade_of(prices, 1, T, K, last, "b")
    assert (1 + after.value) / (1 + base_.value) == pytest.approx(98 / 97.2)


@pytest.mark.parametrize("hold", [5, 20])
def test_the_baseline_is_the_engine_trade_by_trade(hold):
    market, ended, rng = entry.random_market()
    last = len(market.panel.sessions) - 1
    names = entry.random_names(rng, T, last - hold + 1)
    picks = bb.tradable_picks({s + 1: n for s, n in names.items()}, ended, Counter())
    done = pr.simulate(picks, bb.exit_quote(market, ended), T + 1, last, hold, 5)
    assert {p.how for p in done.positions} >= {"close", "delayed"}
    prices = tool.Prices(market, ended)
    assert tool.same_as_engine(prices, done.positions, hold, last) == len(
        done.positions
    )
    done.positions[0].proceeds = done.positions[0].proceeds * 1.001
    with pytest.raises(tool.TimingError, match="engine's return"):
        tool.same_as_engine(prices, done.positions, hold, last)


def test_no_method_buys_what_the_baseline_cannot():
    market, ended, _ = entry.random_market(seed=11)
    prices = tool.Prices(market, ended)
    blocked = 0
    for name in range(1, 10):
        for s in range(1, len(market.panel.sessions)):
            opened = tool.buy_leg(prices, name, s, "open")
            closed = tool.buy_leg(prices, name, s, "close")
            if opened.session is None:
                blocked += 1
                assert closed.session is None
    assert blocked


# --- the difference, the pool and the names missed ---------------------------------------------


def test_the_missed_are_cash_and_the_pool_is_taken_off():
    tail = ((108, 109, 107, 108), (109, 110, 108, 109))
    one = path(*tail)
    two = path(*tail, first=(103, 110, 102, 110))
    three = path(*tail, first=(102, 103, 99, 100))
    two.instrument_id, three.instrument_id = 2, 3
    prices, last = prices_of(one, two, three)
    names, top = {T: [1, 2, 3]}, {T: [1, 2]}
    traded = {
        m: {(T, n): tool.trade_of(prices, n, T, K, last, m) for n in names[T]}
        for m in tool.METHODS
    }
    got, series = tool.method_block(
        prices, prices.market.panel, top, names, traded, "a", K, last
    )
    net = {n: traded["base"][T, n].value for n in names[T]}
    first = traded["a"][T, 1].value - net[1]
    third = traded["a"][T, 3].value - net[3]
    assert got["per_trade"] == pytest.approx((first - net[2]) / 2)
    assert got["from_bought"] == pytest.approx(first / 2)
    assert got["from_missed"] == pytest.approx(-net[2] / 2)
    assert (got["due"], got["bought"], got["missed"]) == (2, 1, {"limit_up_close": 1})
    whole = (first - net[2] + third) / 3
    assert series["pool"][T] == pytest.approx(whole)
    assert got["less_pool"]["main"]["mean"] == pytest.approx(got["per_trade"] - whole)
    assert got["less_rest_mean"] == pytest.approx(got["per_trade"] - third)
    missed = got["missed_names"]
    assert missed["baseline"]["mean"] == pytest.approx(net[2])
    assert missed["if_bought"]["mean"] == pytest.approx(108 * SELL / (110 * BUY) - 1)


def test_the_inventory_counts_and_shows_no_price():
    items = [
        path(QUIET, DOWN, (85, 88, 82, 86), first=(103, 110, 102, 110)),
        path((95, 96, 90, 90), QUIET, QUIET),
        path(QUIET, QUIET, QUIET, first=(110, 110, 110, 110)),
    ]
    for number, item in enumerate(items, start=1):
        item.instrument_id = number
    prices, last = prices_of(*items)
    got = tool.inventory_block(prices, {T: [1, 2, 3]}, K, last)
    assert got == {
        "due": 3, "bought_open": 2, "buy_limit_up": 1, "buy_limit_up_close": 1,
        "close_sale_close": 2, "open_sale_delayed": 1, "open_sale_next_open": 1,
        "next_open_locked_down": 1, "next_open_waited_sessions": 1,
        "close_at_limit_down": 1, "ex_date_last_night": 0,
    }  # fmt: skip
    assert all(isinstance(count, int) for count in got.values())


# --- the conclusions --------------------------------------------------------------------------------


def block(mean, half, trimmed=None):
    one = {
        "mean": mean, "error": half / 3,
        "shared_low": mean - half, "shared_high": mean + half,
    }  # fmt: skip
    return {"main": one, "wide": one, "trimmed": mean if trimmed is None else trimmed}


@pytest.mark.parametrize(
    ("explore", "used", "expected"),
    [
        (block(0.004, 0.003), block(0.001, 0.009), "large"),
        (block(-0.004, 0.003), block(-0.001, 0.009), "large"),
        (block(0.004, 0.003), block(-0.001, 0.009), "unclear"),
        (block(0.004, 0.003, trimmed=-0.001), block(0.001, 0.009), "unclear"),
        (block(0.0025, 0.002), block(0.001, 0.009), "direction"),
        (block(0.001, 0.002), block(0.001, 0.009), "small"),
        (block(0.002, 0.001), block(0.001, 0.009), "small"),
        (block(0.001, 0.002), block(0.006, 0.005), "unclear"),
        (block(0.001, 0.005), block(0.001, 0.009), "unclear"),
    ],
)
def test_the_conclusions(explore, used, expected):
    assert tool.conclude(explore, used) == expected


def test_a_small_difference_still_says_its_direction():
    apart, used = block(0.002, 0.001), block(0.001, 0.009)
    assert tool.conclude(apart, used) == "small" and tool.direction_told(apart, used)
    for explore, later in (
        (block(0.001, 0.002), used),  # the interval holds 0
        (apart, block(-0.001, 0.009)),
        (block(0.002, 0.001, trimmed=-0.0001), used),
    ):
        assert tool.conclude(explore, later) == "small"
        assert not tool.direction_told(explore, later)


def test_the_shared_interval_and_the_largest_days():
    rng = random.Random(3)
    values = [rng.gauss(0, 0.01) for _ in range(400)]
    got = tool.interval(values, 20)
    # Four conclusions: t(1 − 0.05 ÷ 8, 19) = 2.7586 against t(0.975, 19) = 2.0930
    assert (got["shared_high"] - got["mean"]) / got["error"] == pytest.approx(
        2.7586, abs=1e-3
    )
    assert (got["high"] - got["mean"]) / got["error"] == pytest.approx(2.0930, abs=1e-3)
    assert tool.TESTS == 4
    assert tool.trimmed_mean([0.0] * 98 + [0.5, -0.9]) == pytest.approx(0.5 / 99)


# --- the run ------------------------------------------------------------------------------------------


@pytest.fixture
def folders(allowed, tmp_path):
    """evidence/1697 and evidence/1842 of the fixture, the used segment."""

    grid, lists = tmp_path / "1697", tmp_path / "1842"
    assert base.command(hg, [*allowed, "--out", str(grid / "run")]) == 0
    base.sums(grid, tool.hp.INPUTS)
    args = [*allowed, "--evidence", str(grid), "--out", str(lists / "run1")]
    assert base.command(ec, [*args, "--segment", "used"]) == 0
    cells = [f"run1/cells/{p.name}" for p in (lists / "run1" / "cells").iterdir()]
    base.sums(lists, [f"{base.tool.LISTS}/{s}.json" for s in tool.SEGMENTS] + cells)
    return allowed, grid, lists


def run_args(folders, out):
    allowed, grid, lists = folders
    return ["run", *allowed, "--lists", str(lists), "--evidence", str(grid),
            "--segment", "used", "--pool", "short_pool", "--out", str(out)]  # fmt: skip


def test_nothing_runs_before_the_decision(folders, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(tool, "DECISION", "")
    assert base.command(tool, run_args(folders, tmp_path / "x")) == 3
    assert "not approved" in capsys.readouterr().out
    assert not (tmp_path / "x").exists()


def test_two_runs_are_the_same_bytes(folders, tmp_path):
    first, second = tmp_path / "a", tmp_path / "b"
    for out in (first, second):
        assert base.command(tool, run_args(folders, out)) == 0
    files = sorted(
        p.relative_to(first)
        for p in first.rglob("*")
        if p.is_file() and p.name != "timings.json" and "raw" not in p.parts
    )
    assert len(files) == 3  # the cell, its list dates and its trades
    for name in files:
        assert (first / name).read_bytes() == (second / name).read_bytes(), name
    cell = json.loads((first / "cells" / "used-short_pool.json").read_text("utf-8"))
    assert cell["baseline_check"] == "same"
    assert set(cell["methods"]) == set(tool.METHODS)
    # The report, on this cell standing in for all four.
    cells = {
        (s, p): {**cell, "segment": s, "pool": p, "hold": tool.HOLDS[p]}
        for s in tool.SEGMENTS
        for p in tool.HOLDS
    }
    found = tool.verdicts(cells)
    assert [(v["method"], v["judged"]) for v in found[:3]] == [
        ("a", True), ("b", True), ("c", False),
    ]  # fmt: skip
    text = tool.markdown(list(cells.values()), found, cell["source"])
    assert "方向分不分得出" in text and tool.DECISION in text
    # Imagined fills are never the headline (決定 8074761375).
    assert "如果收盤買得到" not in text.split("## 逐筆拆帳")[0]


def test_a_different_baseline_stops_the_run(folders, tmp_path, capsys):
    _, grid, _ = folders
    path_ = grid / "run" / "tables.json"
    tables = json.loads(path_.read_text("utf-8"))
    tables["segments"]["used"]["pools"]["short_pool"]["5"]["top5"]["all"][
        "expectancy"
    ] = 0.5
    path_.write_text(json.dumps(tables), encoding="utf-8")
    base.sums(grid, tool.hp.INPUTS)
    assert base.command(tool, run_args(folders, tmp_path / "x")) == 3
    assert "expectancy" in capsys.readouterr().out
    assert not (tmp_path / "x" / "cells").exists()


def test_the_definitions_are_pinned():
    assert tool.definitions_sha256() == DEFINITIONS_SHA256
