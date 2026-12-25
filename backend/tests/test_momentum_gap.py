"""momentum_gap (#1896): the four blocks add up on the same money, the
intervals, the conclusions fixed beforehand and the near band."""

from __future__ import annotations

import csv
import importlib.util
import json
import math
import random
import statistics
import sys
from pathlib import Path

import pytest

_BASE = Path(__file__).resolve().parent / "test_momentum_baseline.py"
_spec = importlib.util.spec_from_file_location("_gap_base", _BASE)
base = importlib.util.module_from_spec(_spec)
sys.modules["_gap_base"] = base
_spec.loader.exec_module(base)
copy_db, allowed, inputs = base.copy_db, base.allowed, base.inputs
mb, bb, pr, lib = base.tool, base.bb, base.pr, base.lib
tool = base._tool("momentum_gap")

DAY = base.DAY


# --- the intervals ---------------------------------------------------------------------


def test_the_error_is_the_block_bootstrap_s():
    rng = random.Random(1)
    values, level = [], 0.0
    for _ in range(400):
        level = 0.6 * level + rng.gauss(0, 1)
        values.append(level)
    # Blocks of one: the plain standard error of a mean.
    plain = statistics.stdev(values) / math.sqrt(len(values))
    assert tool.block_error(values, 1) == pytest.approx(plain)
    # Longer blocks see the autocorrelation; the resamples spread as much.
    error = tool.block_error(values, 20)
    assert error > 1.5 * plain
    low, high = tool.resampled(values, 20)
    without = error * math.sqrt(19 / 20)
    assert (high - low) / 2 == pytest.approx(1.96 * without, rel=0.05)
    assert tool.resampled(values, 20) == (low, high)


def test_the_block_goes_round_the_end():
    assert tool.circular_sums([1.0, 2.0, 4.0], 2) == [3.0, 6.0, 5.0]
    assert tool.block_error([1.0] * 39, 20) is None  # one block


def test_the_days_needed_scale_with_the_square():
    rng = random.Random(2)
    values = [rng.gauss(0, 0.01) for _ in range(400)]
    got = tool.interval(values, 20, 0.0005)
    assert got["low"] < got["mean"] < got["high"]
    # t(0.975, 19) = 2.0930 and t(0.80, 19) = 0.8610
    assert got["detectable"] == pytest.approx(
        (2.0930 + 0.8610) * got["error"], rel=1e-4
    )
    half = tool.interval(values, 20, 0.00025)
    assert half["days_needed"] == pytest.approx(4 * got["days_needed"], abs=4)
    assert (tool.block_length(5), tool.block_length(10), tool.block_length(20)) == (
        20, 20, 40,
    )  # fmt: skip


def both(mean, half, wide=None):
    def one(h):
        return {"mean": mean, "low": mean - h, "high": mean + h}

    return {"main": one(half), "wide": one(half if wide is None else wide)}


def test_the_three_conclusions():
    flat = both(0.1, 5.0)
    assert tool.conclude(both(1.5, 1.0), flat, 1.0) == "large"
    assert tool.conclude(both(-1.5, 1.0), both(-0.1, 5.0), 1.0) == "large"
    assert tool.conclude(both(1.5, 1.0), both(-0.1, 5.0), 1.0) == "unclear"  # the sign
    assert tool.conclude(both(1.5, 1.0, 2.0), flat, 1.0) == "unclear"  # one length only
    assert tool.conclude(both(0.9, 0.5), flat, 1.0) == "unclear"  # apart, not large
    assert tool.conclude(both(0.3, 0.5), flat, 1.0) == "small"
    assert tool.conclude(both(0.3, 0.5), both(2.0, 1.0), 1.0) == "unclear"  # the veto
    assert tool.conclude(both(0.3, 0.7), flat, 1.0) == "unclear"  # the end touches
    assert tool.conclude(flat, both(2.0, 1.0), 1.0) == "unclear"  # used never decides


def test_item_137_needs_both_segments_at_the_bound():
    def cells(explore, used):
        return {
            (s, 5): {"band": {"difference": {"main": {"mean": mean}}}}
            for s, mean in (("explore", explore), ("used", used))
        }

    assert tool.item_137(cells(0.0034, 0.005), "short_pool")["holds"]
    assert not tool.item_137(cells(0.00339, 0.005), "short_pool")["holds"]
    assert not tool.item_137(cells(0.005, -0.001), "short_pool")["holds"]


# --- the blocks ------------------------------------------------------------------------------


def test_the_blocks_add_up_every_day_or_the_run_stops():
    rng = random.Random(4)
    names = [
        "universe",
        *(f"{side}_{s}" for side in tool.SIDES for s in tool.CHAIN[1:]),
    ]
    series = {name: [rng.gauss(0, 0.02) for _ in range(50)] for name in names}
    got = tool.blocks_of(series)
    for k in range(50):
        parts = sum(got[block][k] for block in tool.BLOCKS)
        assert parts == pytest.approx(
            series["list_net"][k] - series["momentum_net"][k], abs=1e-14
        )
        mine = sum(got[f"list_{block}"][k] for block in tool.BLOCKS)
        assert series["universe"][k] + mine == pytest.approx(series["list_net"][k])
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(tool, "TOLERANCE", -1.0)
        with pytest.raises(tool.GapError):
            tool.blocks_of(series)


def test_ideal_fills_only_unlock_the_limits():
    market, rng = base.walk()
    quote = bb.exit_quote(market, {})
    last = len(market.panel.sessions) - 1
    picks = {s: rng.sample(range(1, 10), 6) for s in range(1, 65)}
    real = pr.simulate(picks, quote, 1, last, 5, 5)
    done = pr.simulate(picks, tool.ideal(quote), 1, last, 5, 5)
    assert real.counts["limit_up"] and real.counts["limit_down"]
    assert not done.counts["limit_up"] and not done.counts["limit_down"]
    halted = pr.Quote(10.0, 10.0, False, locked_up=True)
    assert not tool.ideal(lambda name, s: halted)(1, 1).tradable
    assert tool.ideal(lambda name, s: None)(1, 1) is None


# --- the band ----------------------------------------------------------------------------------


def test_the_band_s_edges_and_nothing_after_t():
    lots = {1: 2_499, 2: 2_500, 3: 4_999, 4: 5_000, 5: 9_999, 6: 10_000}
    items = [base.stock(n, volume=v * 1000.0) for n, v in lots.items()]
    halted = base.stock(7, volume=6_000_000.0)
    panel = base.market_of([*items, halted]).panel
    days = list(panel.sessions)

    def sides():
        item = tool.Universe(panel, days, base.T)
        return [item.between(low * 5000, high * 5000)
                for low, high in (tool.OUTSIDE, tool.INSIDE)]  # fmt: skip

    assert sides() == [[2, 3], [4, 5, 7]]
    for item in items:
        for at in range(base.T + 1, len(item.dates)):
            item.volume[at] = 9e9
            item.close[at] = 1.0
    assert sides() == [[2, 3], [4, 5, 7]]
    items[1].volume[base.T] = 0.0  # a bar it does read
    assert sides()[0] == [3]


def test_a_day_s_trades_are_the_engine_s_own():
    market, rng = base.walk()
    quote = bb.exit_quote(market, {})
    last = len(market.panel.sessions) - 1
    delayed = 0
    for buy in range(1, 60):
        names = rng.sample(range(1, 10), 6)
        got = tool.day_trades(names, quote, buy, last, 5, {})
        full = pr.simulate({buy: names}, quote, buy, last, 5, None)
        returns = [r for p in full.positions if (r := bb.trade_return(p)) is not None]
        assert got["mean"] == (statistics.fmean(returns) if returns else None)
        counts = got["counts"]
        assert counts["due"] == 6 == counts["bought"] + counts["limit_up"]
        assert counts["bought"] == sum(
            counts[k] for k in ("sold_when_due", "delayed", "unsold")
        )
        delayed += counts["delayed"]
    assert delayed


def test_the_breakeven_slippage_brings_the_mean_to_zero():
    gross, net = 1.02, 1.02 * mb.cost_factor() - 1
    slippage = tool.breakeven_slippage(net)
    kept = gross * (1 - slippage) * (1 - pr.FEE - pr.TAX)
    assert kept / ((1 + slippage) * (1 + pr.FEE)) == pytest.approx(1.0)
    assert slippage > pr.SLIPPAGE
    assert tool.breakeven_slippage(mb.cost_factor() - 1) is None


def test_the_capacity_is_one_percent_of_the_mean_volume():
    items = [base.stock(1, volume=3_000_000.0)]
    market = base.market_of(items)
    item = tool.Universe(market.panel, list(market.panel.sessions), base.T)
    assert tool.capacity(market, item, [1]) == [
        pytest.approx(3_000_000)
    ]  # 30,000 × 100


# --- the command on #1604's fixture -------------------------------------------------------------


@pytest.fixture
def gap_args(inputs, tmp_path):
    """#1875's own output on the fixture as the evidence; the used segment."""

    folder = tmp_path / "1875"
    made = ["--out", str(folder / "run1"), "--pool", "short_pool", "--hold", "5"]
    assert base.command(mb, [*inputs, *made]) == 0
    base.sums(
        folder,
        ["run1/momentum/used.json", "run1/cells/used-short_pool-K5.json"],
    )
    args = list(inputs)
    args[args.index("--evidence") + 1] = str(folder)
    return [*args, "--pool", "short_pool", "--hold", "5"], folder


def test_a_cell_is_1875_s_then_adds_up_twice(gap_args, tmp_path):
    args, _ = gap_args
    outs = [tmp_path / "a", tmp_path / "b"]
    for out in outs:
        assert base.command(tool, [*args, "--out", str(out)]) == 0
    written = sorted(p.relative_to(outs[0]) for p in outs[0].glob("*/used-*"))
    assert [p.parts[0] for p in written] == ["band", "cells", "daily"]
    for name in written:
        assert (outs[0] / name).read_bytes() == (outs[1] / name).read_bytes()
    cell = json.loads((outs[0] / written[1]).read_text("utf-8"))
    with (outs[0] / written[2]).open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    # The stored days redo the total without the database.
    total = [float(r["list_net"]) - float(r["momentum_net"]) for r in rows]
    stored = {name: cell["blocks"][name]["main"]["mean"] for name in cell["blocks"]}
    assert stored["total"] == statistics.fmean(total)
    assert sum(stored[b] for b in tool.BLOCKS) == pytest.approx(stored["total"])
    first = cell["fill_first"]
    assert first["screen"] + first["rank"] + stored["cost"] == pytest.approx(
        stored["total"]
    )
    assert sum(y["sessions"] for y in cell["years"]) == len(rows)
    assert not (outs[0] / "summary.md").exists()  # not every cell
    assert base.command(tool, [*args, "--out", str(outs[0])]) == 3  # not empty


def test_a_cell_unlike_1875_stops_the_run(gap_args, tmp_path):
    args, folder = gap_args
    name = "run1/cells/used-short_pool-K5.json"
    cell = json.loads((folder / name).read_text("utf-8"))
    cell["methods"]["momentum"]["net"]["return"] += 1e-12
    (folder / name).write_text(json.dumps(cell), encoding="utf-8")
    out = tmp_path / "out"
    assert base.command(tool, [*args, "--out", str(out)]) == 3  # its sha256
    assert not out.exists()
    base.sums(folder, ["run1/momentum/used.json", name])
    assert base.command(tool, [*args, "--out", str(out)]) == 3
    assert not (out / "cells").exists()


def test_the_report_of_every_cell(gap_args, tmp_path):
    args, _ = gap_args
    out = tmp_path / "out"
    assert base.command(tool, [*args, "--out", str(out)]) == 0
    one = json.loads(next((out / "cells").iterdir()).read_text("utf-8"))
    cells = {
        (s, p, k): {**one, "segment": s, "pool": p, "hold": k,
                    "bound": tool.MEANINGFUL / k}
        for s in tool.SEGMENTS for p in tool.MAIN for k in tool.HOLDS
    }  # fmt: skip
    # The fixture is a month long: give the judged series an interval.
    long = [random.Random(k).gauss(0, 0.01) for k in range(400)]
    for (_, _, hold), cell in cells.items():
        judged = tool.intervals(long, hold, cell["bound"], resample=False)
        cell["blocks"] = {name: judged for name in one["blocks"]}
    tool.write_report(out, cells, one["source"])
    text = (out / "summary.md").read_text("utf-8")
    for note in (tool.LABEL, *tool.NOTES):
        assert note in text
    assert " 年 |" in text and "分不出來" in text
    found = json.loads((out / "verdict.json").read_text("utf-8"))["pools"]
    assert [v["pool"] for v in found] == list(tool.MAIN)


def test_no_option_for_the_unread_segments():
    for segment in ("validation", "reserve"):
        with pytest.raises(SystemExit):
            tool._parser().parse_args(
                ["--db", "x", "--out", "x", "--lists", "x", "--evidence", "x",
                 "--segment", segment]
            )  # fmt: skip
