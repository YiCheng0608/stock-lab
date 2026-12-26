"""simple_baselines (#1917): the two fixed rules choose with what T's close
knows, are traded as #1875's and #1905's lists are, and stop when those are
not reproduced."""

from __future__ import annotations

import csv
import importlib.util
import json
import random
import statistics
import sys
from collections import Counter
from datetime import timedelta
from pathlib import Path

import pytest

_BASE = Path(__file__).resolve().parent / "test_rank_ablation.py"
_spec = importlib.util.spec_from_file_location("_simple_base", _BASE)
ablation = importlib.util.module_from_spec(_spec)
sys.modules["_simple_base"] = ablation
_spec.loader.exec_module(ablation)
base, copy_db, allowed, inputs = (
    ablation.base, ablation.copy_db, ablation.allowed, ablation.inputs
)  # fmt: skip
ablation_args = ablation.ablation_args
series, market_of = base.series, base.market_of
bb, pr, mb, mg, ra = ablation.bb, ablation.pr, ablation.mb, ablation.mg, ablation.tool
tool = base._tool("simple_baselines")

DEFINITIONS_SHA256 = "ee17d968f4af2af83ce9c02cf6cb1a0b4b52cdc5724048ec1c2a121f408a401b"
T = 80
DAY = base.DAY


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
    assert found["reversal"]["ten_names_share"] == 1.0
    assert tool.ten_names_share([{k, 99} for k in range(12)]) == 21 / 24


# --- the same money, trades and costs ----------------------------------------------------


def listed(market, rng, sessions):
    """Random lists of the walk's nine stocks for every method."""

    def days():
        return [
            bb.Day(market.panel.sessions[s],
                   [bb.Pick(n, r, ()) for r, n in enumerate(rng.sample(range(1, 10), 7))],
                   [], {}, "")
            for s in range(sessions)
        ]  # fmt: skip

    return {name: days() for name in tool.TOPS}


def test_every_method_s_batch_is_1905_s_on_its_own_buys():
    market, rng = base.walk()
    panel = market.panel
    panel.index_close.update({d: 1000.0 + k for k, d in enumerate(panel.sessions)})
    lists, end = listed(market, rng, 60), len(panel.sessions) - 1
    quote = bb.exit_quote(market, {})
    got, rows = tool.batch_of(market, lists, {}, end, "short_pool", quote)
    for name in tool.TOPS:
        theirs, their_rows = ra.batch_of(market, lists[name], {}, end, quote)
        assert [[r[0], *r[2:]] for r in rows if r[1] == name] == their_rows
        for hold, block in got["methods"][name]["holds"].items():
            other = theirs["holds"][hold]
            for key in ("every", "apart", "per_session", "due", "bought", "limit_up",
                        "delayed", "valued_at_the_end", "less_taiex"):  # fmt: skip
                assert block[key] == other[key], (name, hold, key)
        for hold, block in got["methods"][name]["per_session_less_5"].items():
            assert block["main"]["mean"] == pytest.approx(
                theirs["per_session_less_5"][hold]["net"]["main"]["mean"]
            )
    # Only the list's own pool is the pool: the others are held against it too.
    mine = got["methods"]["list"]["holds"]["5"]["less_pool"]
    assert (
        mine
        == ra.batch_of(market, lists["list"], {}, end, quote)[0]["holds"]["5"][
            "less_pool"
        ]
    )
    pool = pr.simulate(
        {s + 1: bb.selected_ids(lists["list"][s].short) for s in range(50)},
        quote, 1, end, 5, None,
    )  # fmt: skip
    by_date = {}
    for p in pool.positions:
        by_date.setdefault(p.bought, []).append(ra.valued(p, Counter()))
    own = {}
    for day, name, _, net_5, *_ in rows:
        if name == "low_vol":
            own.setdefault(day, []).append(net_5)
    at = {d.isoformat(): k + 1 for k, d in enumerate(panel.sessions)}
    gaps = [
        statistics.fmean(v) - statistics.fmean(by_date[at[day]])
        for day, v in own.items()
    ]
    less = got["methods"]["low_vol"]["holds"]["5"]["less_pool"]["main"]
    assert less["mean"] == pytest.approx(statistics.fmean(gaps))


def test_a_buy_without_cash_has_the_return_of_its_prices():
    market, rng = base.walk()
    end = len(market.panel.sessions) - 1
    quote = bb.exit_quote(market, {})
    picks = {s: rng.sample(range(1, 10), 5) for s in range(1, 51)}
    checked = Counter()
    for hold in tool.HOLDS:
        for p in pr.simulate(picks, quote, 1, end, hold, 5).positions:
            counts, plain = Counter(), Counter()
            expected = ra.valued(p, plain)
            assert tool.batch_return(p, quote, counts) == expected
            p.cost, p.units = 0.0, 0.0
            p.proceeds = None if p.sold is None else 0.0
            assert tool.batch_return(p, quote, counts) == pytest.approx(expected)
            assert counts["no_cash"] == 1
            checked[p.how] += 1
    assert checked["close"] and checked["delayed"]


def test_an_account_locked_in_keeps_the_batch():
    """Every name of the first buy locked limit-down past the next buy."""

    n, last = 60, 59
    down = {}
    for k in range(5):  # sessions 20, 21: due (K = 20) and the day after
        down[20 + k] = 100 * 0.9 ** (k + 1)
    items = []
    for name in range(1, 11):
        closes = [100.0] * n
        if name <= 5:
            for s in range(20, n):
                closes[s] = down.get(s, 80.0)
        items.append(series(name, closes, opens=list(closes)))
    market = market_of(items)
    panel = market.panel
    panel.index_close.update({d: 1000.0 for d in panel.sessions})
    first = [bb.Pick(k, k, ()) for k in range(1, 6)]
    later = [bb.Pick(k, k, ()) for k in range(6, 11)]
    days = [
        bb.Day(panel.sessions[s], first if s == 0 else later, [], {}, "")
        for s in range(last)
    ]
    lists = {name: days for name in tool.TOPS}
    got, rows = tool.batch_of(
        market, lists, {}, last, "short_pool", bb.exit_quote(market, {})
    )
    holds = got["methods"]["reversal"]["holds"]
    assert [holds[k]["no_cash"] for k in ("5", "10", "20")] == [0, 0, 5]
    assert holds["5"]["bought"] == holds["20"]["bought"] == 5 * got["list_dates"]
    flat = mb.cost_factor() - 1
    day = panel.sessions[20].isoformat()
    values = [r[5] for r in rows if r[0] == day and r[1] == "reversal"]
    assert values == pytest.approx([flat] * 5)


# --- the command on #1604's fixture --------------------------------------------------------


@pytest.fixture
def simple_args(ablation_args, tmp_path):
    out = tmp_path / "1905"
    assert base.command(ra, [*ablation_args, "--out", str(out / "run1")]) == 0
    base.sums(out, ["run1/batch/used.csv"])
    return ablation_args


def test_a_cell_is_1875_s_and_the_days_redo_the_differences(simple_args, tmp_path):
    outs = [tmp_path / "a", tmp_path / "b"]
    for out, jobs in zip(outs, ("1", "3")):
        args = [*simple_args, "--jobs", jobs, "--out", str(out)]
        assert base.command(tool, args) == 0
    written = sorted(
        p.relative_to(outs[0]) for p in outs[0].rglob("*")
        if p.is_file() and p.name != "timings.json" and "raw" not in p.parts
    )  # fmt: skip
    assert {str(p) for p in written} == {
        "inventory.json", "inventory.md", "lists/used.json",
        "batch/used-short_pool.json", "batch/used-short_pool.csv",
        *(f"cells/{c}.json" for c in ablation.CELLS),
        *(f"daily/{c}.csv" for c in ablation.CELLS),
    }  # fmt: skip
    for name in written:
        assert (outs[0] / name).read_bytes() == (outs[1] / name).read_bytes(), name
    cell = json.loads((outs[0] / "cells/used-short_pool-K5.json").read_text("utf-8"))
    with (outs[0] / "daily/used-short_pool-K5.csv").open(encoding="utf-8") as handle:
        days = list(csv.DictReader(handle))
    for a, b in tool.PAIRS:
        other = b if b == tool.TAIEX else f"{b}_net"
        gaps = [float(d[f"{a}_net"]) - float(d[other]) for d in days]
        stored = cell["pairs"][f"{a}-{b}"]["net"]["main"]
        assert stored["mean"] == statistics.fmean(gaps)
    # One start, one money and one cost for every method.
    for m in cell["methods"].values():
        assert m["samples"]["matured"] == cell["list_dates"]
        for kind in ("every",):
            if m[kind]["trades"]:
                assert 1 + m[kind]["expectancy"] == pytest.approx(
                    (1 + m[kind]["expectancy_gross"]) * mb.cost_factor()
                )
    assert base.command(tool, [*simple_args, "--out", str(outs[0])]) == 3  # not empty


@pytest.mark.parametrize("which", ["1875", "1905"])
def test_a_list_unlike_the_earlier_ones_stops_the_run(which, simple_args, tmp_path):
    folder = tmp_path / which
    names = [
        line.split()[1] for line in (folder / "SHA256SUMS").read_text().splitlines()
    ]
    name = next(n for n in names if "K5.json" in n or "batch" in n)
    text = (folder / name).read_text("utf-8")
    if which == "1875":
        cell = json.loads(text)
        cell["methods"]["momentum"]["net"]["return"] += 1e-12
        changed = json.dumps(cell)
    else:
        changed = text.replace("0.", "0.1", 1)
    assert changed != text
    (folder / name).write_text(changed, encoding="utf-8")
    out = tmp_path / "out"
    assert base.command(tool, [*simple_args, "--out", str(out)]) == 3  # its sha256
    assert not out.exists()
    base.sums(folder, names)
    assert base.command(tool, [*simple_args, "--out", str(out)]) == 3
    assert not (out / "summary.md").exists() and not (out / "batch").exists()


def test_the_first_step_computes_no_return(simple_args, tmp_path, monkeypatch):
    def refused(*_args, **_kwargs):
        raise AssertionError("a return was computed")

    monkeypatch.setattr(pr, "simulate", refused)
    out = tmp_path / "out"
    assert base.command(tool, [*simple_args, "--ranks", "--out", str(out)]) == 0
    assert not (out / "cells").exists() and (out / "inventory.md").exists()


def test_the_report_of_every_cell(simple_args, tmp_path):
    out = tmp_path / "out"
    assert base.command(tool, [*simple_args, "--out", str(out)]) == 0
    one = json.loads((out / "cells/used-short_pool-K5.json").read_text("utf-8"))
    found = json.loads((out / "inventory.json").read_text("utf-8"))["segments"]["used"]
    batch = json.loads((out / "batch/used-short_pool.json").read_text("utf-8"))
    rng = random.Random(1)
    cells = {}
    for s in tool.SEGMENTS:
        for p in tool.POOLS:
            for k in tool.HOLDS:
                bound = mg.MEANINGFUL / k
                noise = [rng.gauss(0, 0.0005) for _ in range(400)]
                better = [v + 0.01 for v in noise]
                pairs = {
                    name: {**pair, "net": ra.intervals(noise, k, bound, tool.FAMILY)}
                    for name, pair in one["pairs"].items()
                }
                pairs["list-low_vol"]["net"] = ra.intervals(
                    better, k, bound, tool.FAMILY
                )
                cells[s, p, k] = {
                    **one, "segment": s, "pool": p, "hold": k, "bound": bound,
                    "pairs": pairs,
                }  # fmt: skip
    batches = {(s, p): batch for s in tool.SEGMENTS for p in tool.POOLS}
    tool.write_report(
        out, cells, batches, {s: found for s in tool.SEGMENTS}, one["source"]
    )
    text = (out / "summary.md").read_text("utf-8")
    for note in (
        tool.LABEL,
        *tool.NOTES,
        "同一批：排除幾筆",
        "排得滿幾天",
        "「60 日低波動」的結論只適用於這個前 5 名",
    ):
        assert note in text
    assert "沒有子帳戶沒有現金的買進" in text
    batch["methods"]["momentum"]["holds"]["20"]["no_cash"] = 5
    (line,) = tool.no_cash_lines({("used", "short_pool"): batch})
    assert "已用段、短線池、簡單動能、K＝20 有 5 筆" in line and "實際買不到" in line
    rows = json.loads((out / "verdict.json").read_text("utf-8"))["pairs"]
    assert [r["result"] for r in rows] == ["small", "carries"]


def test_a_direction_told_apart_is_said_beside_the_category():
    def both(low, high, wide_low=None):
        one = {"joint_low": low, "joint_high": high}
        return {"main": one, "wide": {**one, "joint_low": wide_low or low}}

    assert tool.direction(both(0.1, 0.2)) and tool.direction(both(-0.2, -0.1))
    assert not tool.direction(both(0.1, 0.2, wide_low=-0.1))
    said = {
        (result, way): tool.result_text({"result": result, "direction": way})
        for result in ("unclear", "small", "carries")
        for way in (True, False)
    }
    assert said["unclear", True] == "分不出來（方向分得出，不能說夠大）"
    assert said["unclear", False] == "分不出來"
    assert said["small", True] == said["small", False] == tool.RESULTS["small"]


def test_only_the_main_cell_is_concluded_with_three_comparisons():
    assert tool.FAMILY == 3
    assert tool.CONCLUDED == (("list", "reversal"), ("list", "low_vol"))
    assert tool.CONCLUDED_CELL == ("short_pool", mb.MAIN["short_pool"])


def test_the_definitions_are_the_ones_fixed_before_the_run():
    assert tool.definitions_sha256() == DEFINITIONS_SHA256


def test_no_option_for_the_unread_segments():
    for segment in ("validation", "reserve"):
        with pytest.raises(SystemExit):
            tool._parser().parse_args(
                ["--db", "x", "--out", "x", "--lists", "x", "--evidence", "x",
                 "--segment", segment]
            )  # fmt: skip
