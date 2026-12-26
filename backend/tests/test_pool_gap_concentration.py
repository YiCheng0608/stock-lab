"""pool_gap_concentration (#1926): the stocks add up to the published gap,
the two random lists draw as they say, and nothing is read out of order."""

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

_BASE = Path(__file__).resolve().parent / "test_simple_baselines.py"
_spec = importlib.util.spec_from_file_location("_concentration_base", _BASE)
simple = importlib.util.module_from_spec(_spec)
sys.modules["_concentration_base"] = simple
_spec.loader.exec_module(simple)
base, copy_db, allowed, inputs = (
    simple.base, simple.copy_db, simple.allowed, simple.inputs
)  # fmt: skip
ablation_args, simple_args = simple.ablation_args, simple.simple_args
bb, pr, mb, ra = simple.bb, simple.pr, simple.mb, simple.ra
tool = base._tool("pool_gap_concentration")

DEFINITIONS_SHA256 = "658db0b303d160f858e78b7b344b63690a54d1f5625347cd5c7c32d3517216e4"
DAY = base.DAY


def dates(count):
    return [DAY + timedelta(days=k) for k in range(count)]


# --- the contributions -----------------------------------------------------------------


def test_the_stocks_add_up_with_the_names_the_list_left_out():
    returns = [{1: 0.10, 2: -0.02, 3: 0.04, 4: 0.00}]
    found = tool.contributions([[1, 2]], returns)
    assert found["gap"] == pytest.approx(0.04 - 0.03)
    assert {n: a - b for n, (a, b) in found["stocks"].items()} == pytest.approx(
        {1: 0.05 - 0.025, 2: -0.01 + 0.005, 3: -0.01, 4: 0.0}
    )


def test_a_name_not_bought_has_no_weight_on_either_side():
    # 9 was listed and not filled: the other one holds the whole list.
    found = tool.contributions([[1, 9]], [{1: 0.10, 2: 0.02}])
    assert found["stocks"] == {
        1: pytest.approx((0.10, 0.05)),
        2: pytest.approx((0.0, 0.01)),
    }
    # A date without a buy has no difference: the pool's side goes too.
    two = tool.contributions([[1, 9], [9]], [{1: 0.10, 2: 0.02}, {1: 0.5}])
    assert two["days_without_a_buy"] == 1 and two["days"] == 1
    assert two["stocks"] == found["stocks"]


def test_a_name_bought_again_is_added_and_opposite_dates_cancel():
    returns = [{1: 0.10, 2: 0.0}, {1: -0.10, 2: 0.0}, {1: 0.0, 2: 0.06}]
    found = tool.contributions([[1], [1], [2]], returns)
    parts = {n: a - b for n, (a, b) in found["stocks"].items()}
    assert parts[1] == pytest.approx(0.0, abs=1e-15)
    assert parts[2] == pytest.approx(0.06 / 2 / 3)
    assert found["gap"] == pytest.approx(0.01)
    assert tool.concentration(found["stocks"]) == pytest.approx(1.0)


def test_the_concentration_is_the_squared_shares_and_none_at_zero():
    stocks = {1: (0.03, 0.0), 2: (0.0, 0.01), 3: (0.02, 0.02)}
    assert tool.concentration(stocks) == pytest.approx(0.75**2 + 0.25**2)
    assert tool.concentration({1: (0.02, 0.02)}) is None
    assert tool.concentration({}) is None
    # The list is the whole pool: nothing differs, nothing is divided by 0.
    whole = tool.contributions([[1, 2]], [{1: 0.1, 2: -0.3}])
    assert tool.concentration(whole["stocks"]) is None
    assert tool.shape(whole)["hhi"] is None


def test_the_shape_counts_both_signs():
    found = {"stocks": {1: (0.03, 0.0), 2: (0.0, 0.01), 3: (0.02, 0.02)}}
    shape = tool.shape(found)
    assert (shape["positive"], shape["negative"], shape["zero"]) == (1, 1, 1)
    assert shape["positive_sum"] == 0.03 and shape["negative_sum"] == -0.01
    assert shape["largest_share"]["1"] == pytest.approx(0.75)
    assert shape["largest_share"]["5"] == 1.0


def test_stocks_unlike_the_days_stop_the_run(monkeypatch):
    monkeypatch.setattr(tool, "TOLERANCE", -1.0)
    with pytest.raises(tool.ConcentrationError, match="add up"):
        tool.contributions([[1]], [{1: 0.1, 2: 0.0}])


# --- the two random lists -----------------------------------------------------------------


def lists_of(control, pools, sizes, path=1):
    days = dates(len(pools))
    return tool.drawn(control, path, days, pools, tool.stays(days, pools), sizes)


def test_a_stay_ends_with_one_list_date_away():
    days = dates(4)
    found = tool.stays(days, [[1, 2], [1], [1, 2], [2, 1]])
    assert [f[1] for f in found] == [days[0]] * 4
    assert (found[0][2], found[2][2], found[3][2]) == (days[0], days[2], days[2])
    with pytest.raises(tool.ConcentrationError, match="twice"):
        tool.stays(days[:1], [[1, 1]])


def test_the_daily_draw_is_each_date_s_own_and_even():
    pools = [list(range(1, 11))] * 2000
    found = lists_of("daily", pools, [3] * len(pools))
    assert all(len(set(names)) == 3 for names in found)
    counts = Counter(n for names in found for n in names)
    assert all(abs(counts[n] / 2000 - 0.3) < 0.05 for n in range(1, 11))
    # Independent from one date to the next: 3 of 10 stay.
    assert tool.persistence(found)["stays"] == pytest.approx(0.3, abs=0.03)


def test_a_stay_draws_once_and_only_a_newcomer_can_put_it_out():
    rng = random.Random(4)
    pools = [rng.sample(range(1, 31), 20) for _ in range(300)]
    since = tool.stays(dates(300), pools)
    found = lists_of("spell", pools, [5] * 300)
    left = 0
    for at in range(1, 300):
        for name in set(found[at - 1]) - set(found[at]):
            if name in pools[at]:
                left += 1
                fresh = [n for n in found[at] if since[at][n] == dates(300)[at]]
                assert fresh
    assert left
    same = lists_of("spell", [list(range(1, 21))] * 10, [5] * 10)
    assert all(names == same[0] for names in same)
    # A new stay draws again: over many paths the return is not always taken.
    away = [[*range(1, 11)], [*range(2, 11)], [*range(1, 11)]]
    taken = Counter()
    for path in range(1, 200):
        first, _, last = lists_of("spell", away, [5] * 3, path)
        taken[1 in first, 1 in last] += 1
    assert len(taken) == 4


def test_a_draw_is_the_same_whatever_the_pool_s_order_and_each_path_its_own():
    pools = [list(range(1, 21))] * 5
    turned = [list(reversed(p)) for p in pools]
    for control in tool.CONTROLS:
        one = lists_of(control, pools, [5] * 5)
        assert lists_of(control, turned, [5] * 5) == one
        assert lists_of(control, pools, [5] * 5, path=2) != one
        assert [len(n) for n in lists_of(control, pools, [5, 4, 0, 1, 5])] == [5, 4, 0, 1, 5]  # fmt: skip


def test_the_places_kept_from_the_list_date_before():
    found = tool.persistence([[1, 2], [2, 3], [4], [4, 2]])
    assert found == {"stays": 2 / 5, "names": 4}


# --- the comparison --------------------------------------------------------------------------


def test_the_95th_percentile_is_the_190th_of_199():
    values = list(range(1, 200))
    random.Random(1).shuffle(values)
    found = tool.ordered(values)
    assert (found["p05"], found["median"], found["p95"]) == (10, 100, 190)
    with pytest.raises(tool.ConcentrationError):
        tool.ordered(values[:-1])


@pytest.mark.parametrize(
    ("mine", "daily", "spell", "said"),
    [
        (0.3, 0.2, 0.25, "above_both"),
        (0.3, 0.2, 0.3, "above_daily"),  # equal is not above
        (0.3, 0.4, 0.2, "above_spell"),
        (0.3, 0.3, 0.3, "above_neither"),
        (None, 0.1, 0.1, "not_enough"),
    ],
)
def test_the_answers(mine, daily, spell, said):
    found = {
        "list": mine,
        "daily": {"undefined": 0, "p95": daily},
        "spell": {"undefined": 0, "p95": spell},
    }
    assert tool.answer(found) == said
    found["spell"] = {"undefined": 1}
    assert tool.answer(found) == "not_enough"
    assert said in tool.ANSWERS


def test_the_windows_follow_one_another():
    assert tool.windows_of(150, 60) == [(0, 60), (60, 120)]
    assert tool.windows_of(59, 60) == []


def test_the_costs_add_up_to_the_net():
    for net in (-0.2, 0.0, 0.13):
        gross, fees, slippage = tool.split_costs(net)
        assert gross + fees + slippage == pytest.approx(net)
        assert (1 + gross) * mb.cost_factor() == pytest.approx(1 + net)
        assert fees < slippage < 0


# --- the batch ---------------------------------------------------------------------------------


def walked(ended=None):
    market, rng = base.walk()
    panel = market.panel
    panel.index_close.update({d: 1000.0 + k for k, d in enumerate(panel.sessions)})
    days = simple.listed(market, rng, 60)["list"]
    end = len(panel.sessions) - 1
    quote = bb.exit_quote(market, ended or {})
    return market, days, end, quote


def test_the_gap_is_1905_s_and_the_trades_the_pool_s_own():
    market, days, end, quote = walked()
    batch, rows = ra.batch_of(market, days, {}, end, quote)
    one = tool.prepared(market.panel, days, {}, end)
    returns, fills = tool.returns_of(one, quote, end)
    tool.same_trades(one, rows, returns)
    assert fills[5]["limit_up"]  # some were not bought
    for hold in tool.HOLDS:
        found = tool.contributions(one["list"], returns[hold])
        theirs = batch["holds"][str(hold)]
        assert found["gap"] == pytest.approx(
            theirs["less_pool"]["main"]["mean"], abs=1e-14
        )
        side = tool.side_of(
            one["list"], returns[hold], [s + 1 for s in one["kept"]],
            range(len(one["kept"])),
        )  # fmt: skip
        assert side["every"] == pytest.approx(theirs["every"])  # the last bit
        assert side["not_overlapping"] == theirs["apart"]["trades"]
    rows[0][2] += 1e-9
    with pytest.raises(tool.ConcentrationError, match="not the pool's"):
        tool.same_trades(one, rows, returns)


def test_nothing_after_t_moves_a_list():
    market, days, end, _ = walked()
    before = tool.prepared(market.panel, days, {}, end)
    drawn = [list(tool.paths_of(before, c))[:3] for c in tool.CONTROLS]
    for item in market.panel.series.values():
        for at in range(len(item.close)):
            item.close[at] = item.open[at] = 1.0
    after = tool.prepared(market.panel, days, {}, end)
    assert after == before
    assert [list(tool.paths_of(after, c))[:3] for c in tool.CONTROLS] == drawn


def test_a_name_gone_before_the_buy_is_replaced_as_the_engine_does():
    market, days, end, _ = walked()
    first = bb.selected_ids(days[0].short)
    one = tool.prepared(market.panel, days, {first[0]: (0, 100.0)}, end)
    assert one["list"][0] == first[1:6] and first[0] not in one["pools"][0]
    assert first[0] in one["stays"][0] and one["gone"] > 0


# --- the command on #1604's fixture ---------------------------------------------------------------


@pytest.fixture
def used_segment(simple_args, tmp_path, monkeypatch):
    """The fixture has the used segment only; the command has no such option."""

    monkeypatch.setattr(tool, "SEGMENT", "used")
    out = tmp_path / "1917"
    assert base.command(simple.tool, [*simple_args, "--out", str(out / "run1")]) == 0
    base.sums(out, ["run1/batch/used-short_pool.json"])
    base.sums(tmp_path / "1905", ["run1/batch/used.csv", "run1/batch/used.json"])
    less = json.loads((tmp_path / "1905/run1/batch/used.json").read_text("utf-8"))
    monkeypatch.setattr(
        tool,
        "PUBLISHED",
        {
            k: round(less["holds"][str(k)]["less_pool"]["main"]["mean"] * 100, 2)
            for k in tool.HOLDS
        },
    )
    keep = ("--db", "--min-free-gb", "--first", "--lists", "--evidence")
    return [
        part
        for flag, value in zip(simple_args[::2], simple_args[1::2])
        if flag in keep
        for part in (flag, value)
    ]


def test_two_runs_write_the_same_bytes_and_the_stocks_redo_the_gap(
    used_segment, tmp_path, capsys
):
    outs = [tmp_path / "a", tmp_path / "b"]
    for out in outs:
        assert base.command(tool, [*used_segment, "--out", str(out)]) == 0
    names = {
        p.name for p in outs[0].iterdir() if p.is_file() and p.name != "timings.json"
    }
    assert names == {
        "inventory.json", "inventory.md", "result.json", "stocks.csv", "summary.md"
    }  # fmt: skip
    for name in names:
        assert (outs[0] / name).read_bytes() == (outs[1] / name).read_bytes(), name
    result = json.loads((outs[0] / "result.json").read_text("utf-8"))
    with (outs[0] / "stocks.csv").open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    fills = result["holds"]["5"]
    for column, side in (("list_buys", "list"), ("pool_buys", "pool")):
        bought = sum(int(r[column]) for r in rows if r["hold"] == "5")
        assert bought == fills[side]["fills"]["bought"]
    for hold, block in result["holds"].items():
        parts = [float(r["contribution"]) for r in rows if r["hold"] == hold]
        assert sum(parts) == pytest.approx(block["gap"], abs=1e-13)
        assert block["gap"] == pytest.approx(
            block["less_pool"]["main"]["mean"], abs=1e-13
        )
        assert block["list"]["net"] - block["pool"]["net"] == pytest.approx(
            block["gap"], abs=1e-13
        )
        for control in tool.CONTROLS:
            assert len(block["hhi"][control]["values"]) == tool.PATHS
    assert "前一個名單日也在名單上" in capsys.readouterr().err
    text = (outs[0] / "summary.md").read_text("utf-8")
    assert tool.LABEL in text and tool.ANSWERS[result["answer"]] in text
    assert base.command(tool, [*used_segment, "--out", str(outs[0])]) == 3  # not empty


def test_the_inventory_is_written_before_any_return(
    used_segment, tmp_path, monkeypatch
):
    out, order = tmp_path / "out", []
    real = ra.batch_of

    def watched(*args):
        order.append((out / "inventory.md").exists())
        return real(*args)

    monkeypatch.setattr(tool.ra, "batch_of", watched)
    assert base.command(tool, [*used_segment, "--out", str(out)]) == 0
    assert order == [True]

    def refused(*_args, **_kwargs):
        raise AssertionError("a return was computed")

    monkeypatch.setattr(tool.pr, "simulate", refused)
    ranks = tmp_path / "ranks"
    assert base.command(tool, [*used_segment, "--ranks", "--out", str(ranks)]) == 0
    assert (ranks / "inventory.md").read_bytes() == (out / "inventory.md").read_bytes()
    assert not (ranks / "result.json").exists()


@pytest.mark.parametrize("which", ["1905", "1917", "published", "sha256"])
def test_a_gap_that_is_not_the_earlier_one_stops_the_run(
    which, used_segment, tmp_path, monkeypatch
):
    out = tmp_path / "out"
    if which == "published":
        monkeypatch.setitem(tool.PUBLISHED, 10, 9.99)
    else:
        folder = tmp_path / ("1917" if which == "1917" else "1905")
        listed = [
            line.split()[1] for line in (folder / "SHA256SUMS").read_text().splitlines()
        ]
        path = folder / next(n for n in listed if n.endswith(".json"))
        found = json.loads(path.read_text("utf-8"))
        holds = found["holds"] if which != "1917" else found["methods"]["list"]["holds"]
        holds["5"]["less_pool"]["main"]["mean"] += 1e-15
        path.write_text(json.dumps(found), encoding="utf-8")
        if which != "sha256":
            base.sums(folder, listed)
    assert base.command(tool, [*used_segment, "--out", str(out)]) == 3
    assert not (out / "result.json").exists() and not (out / "stocks.csv").exists()
    assert out.exists() == (which != "sha256")


def test_the_definitions_are_the_ones_fixed_before_the_run():
    assert tool.definitions_sha256() == DEFINITIONS_SHA256
    assert (tool.SEED, tool.PATHS, tool.MAIN, tool.TOP) == (1314, 199, 5, 5)
    assert tool.PUBLISHED == {5: 0.03, 10: 0.08, 20: 0.13}


def test_no_option_for_anything_but_the_explore_segment():
    assert tool.SEGMENT == "explore"
    for extra in (["--segment", "used"], ["--pool", "candidate_pool"], ["--seed", "1"]):
        with pytest.raises(SystemExit):
            tool._parser().parse_args(
                ["--db", "x", "--out", "x", "--lists", "x", "--evidence", "x", *extra]
            )


def test_the_mean_of_the_dates_is_what_the_sides_compare():
    returns = [{1: 0.1, 2: 0.0}, {1: 0.2, 3: 0.0, 4: 0.1}]
    side = tool.side_of([[1, 2], [1, 3, 4]], returns, [1, 2], [0, 1])
    assert side["net"] == pytest.approx(statistics.fmean([0.05, 0.1]))
    assert side["every"]["trades"] == 5 and side["names"] == 4
    assert side["not_overlapping"] == 4  # 1 again the day after
