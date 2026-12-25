"""loss_attribution (#1874): where a trade's return came from and why the
winners were missed, on in-memory panels and #1604's fixture
(test_backtest_baseline.copy_db)."""

from __future__ import annotations

import copy
import csv
import hashlib
import importlib.util
import json
import math
import random
import shutil
import sqlite3
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

import pytest

_BASE = Path(__file__).resolve().parent / "test_backtest_baseline.py"
_spec = importlib.util.spec_from_file_location("_loss_attribution_base", _BASE)
base = importlib.util.module_from_spec(_spec)
sys.modules["_loss_attribution_base"] = base
_spec.loader.exec_module(base)
copy_db = base.copy_db
_tool, series, market_of = base._tool, base.series, base.market_of

lib = _tool("evidence_lib")
portfolio = _tool("portfolio_research")
bb = _tool("backtest_baseline")
sp = _tool("same_pool_compare")
pp = _tool("perf_panel")
hg = _tool("hold_grid")
im = _tool("industry_members")
ms = _tool("mainstream_research")
ec = _tool("entry_compare")
tool = _tool("loss_attribution")

DEFINITIONS_SHA256 = "ab299b64edd6c30dba05ab65fedbc8af9f2a2a1b793b81fb381155f14224af57"
COST = 0.9995 * (1 - 0.001425 - 0.003) / (1.0005 * 1.001425)
DAY0 = base.DAY0


# --- one trade ---------------------------------------------------------------------------


def test_the_blocks_are_worked_by_hand_and_add_up():
    # T's close 100, bought at 105, sold at 94.5; TAIEX −2%, the equal-weight
    # market −5%, the industry −8%.
    net = 94.5 / 105 * COST - 1
    got = tool.split_trade(net, 100.0, 105.0, 94.5, 94.5, -0.02, -0.05, -0.08)
    assert got["market"] == pytest.approx(-0.02)
    assert got["weighting"] == pytest.approx(-0.03)
    assert got["industry"] == pytest.approx(-0.03)
    assert got["stock"] == pytest.approx(-0.055 + 0.08)
    assert got["gap"] == pytest.approx(-0.10 + 0.055)
    assert got["cost"] == pytest.approx(0.9 * (COST - 1))
    assert got["unknown"] == 0 and got["residual"] == pytest.approx(0, abs=1e-12)
    assert math.fsum(got.values()) == pytest.approx(net, abs=1e-12)


def test_no_industry_keeps_the_market_blocks_and_leaves_the_rest_unknown():
    net = 110 / 100 * COST - 1
    got = tool.split_trade(net, 100.0, 100.0, 110.0, 110.0, 0.02, 0.05, None)
    assert (got["market"], got["weighting"]) == (0.02, pytest.approx(0.03))
    assert got["unknown"] == pytest.approx(0.05)
    assert got["industry"] == got["stock"] == 0
    bare = tool.split_trade(net, 100.0, 100.0, 110.0, 110.0, 0.02, None, None)
    assert (bare["weighting"], bare["unknown"]) == (0, pytest.approx(0.08))
    # Without T's close nothing can start from it.
    none = tool.split_trade(net, None, 100.0, 110.0, 110.0, 0.02, 0.05, 0.01)
    assert none["unknown"] == pytest.approx(0.10) and none["gap"] == 0
    for blocks in (got, bare, none):
        assert math.fsum(blocks.values()) == pytest.approx(net, abs=1e-12)


def test_a_delayed_sale_puts_its_last_step_in_the_residual():
    # Held at 90 when it was due, sold at the next open, 85.
    net = 85 / 100 * COST - 1
    got = tool.split_trade(net, 100.0, 100.0, 85.0, 90.0, 0.0, 0.0, 0.0)
    assert got["stock"] == pytest.approx(-0.10)
    assert got["residual"] == pytest.approx(-0.05)
    assert math.fsum(got.values()) == pytest.approx(net, abs=1e-12)


# --- many trades on a random market ---------------------------------------------------------


def member(symbol, code="01"):
    label = im.GROUP_LABELS[im.TWSE][code]
    return ms.Member(im.TWSE, code, label, im.group_id(label), symbol, False)


def random_market(seed=7, stocks=12, sessions=60):
    """Walks with limit days, suspensions and stocks that stop; TAIEX moves."""

    rng = random.Random(seed)
    items = []
    for name in range(1, stocks + 1):
        rows, close = [], 100.0
        for _ in range(sessions if name % 6 else sessions - 20):
            step = rng.choice([-0.1, 0.1, *[rng.uniform(-0.05, 0.05)] * 6])
            new = round(close * (1 + step), 2)
            if abs(step) == 0.1:
                rows.append((new, new, new, new))
            else:
                opened = round(close * (1 + rng.uniform(-0.03, 0.03)), 2)
                rows.append((opened, max(opened, new) + 1, min(opened, new) - 1, new))
            close = new
        opens, highs, lows, closes = (list(c) for c in zip(*rows))
        volumes = [rng.choice([5e5, 2e6, 8e6])] * len(rows)
        item = series(
            name, closes, opens=opens, highs=highs, lows=lows, volumes=volumes
        )
        for at in range(len(item.dates)):
            if rng.random() < 0.05:
                for later in range(at + 1, len(item.suspended)):
                    item.suspended[later] += 1
        items.append(item)
    market = market_of(items)
    level = 20000.0
    for day in market.panel.sessions:
        level *= 1 + rng.uniform(-0.02, 0.02)
        market.panel.index_close[day] = level
    ended = bb.last_bars(market.panel, {k: "delisted" for k in range(6, 99, 6)})
    return market, ended, rng


def members_of(market, snapshots=None):
    # 1..5 Cement, 6..10 Food, 11 alone in Plastic, 12 in no industry.
    codes = {**dict.fromkeys(range(1, 6), "01"), **dict.fromkeys(range(6, 11), "02")}
    rows = [member(f"S{k}", c) for k, c in {**codes, 11: "03"}.items()]
    return ms.build_context(market, snapshots or {DAY0: rows})


@pytest.fixture(scope="module")
def traded():
    market, ended, rng = random_market()
    last = len(market.panel.sessions) - 1
    quote = bb.exit_quote(market, ended)
    lists = {s: rng.sample(range(1, 13), 6) for s in range(21, last - 5)}
    picks = bb.tradable_picks({s + 1: n for s, n in lists.items()}, ended, Counter())
    simulated = portfolio.simulate(picks, quote, 22, last, 5, tool.TOP)
    trades = tool.split_positions(
        market, ended, quote, members_of(market), simulated.positions
    )
    return market, ended, quote, simulated.positions, trades


def test_every_trade_adds_up_to_its_net_return(traded):
    _market, _ended, _quote, positions, trades = traded
    assert any(t is not None and t.how == "delayed" for t in trades)
    for p, t in zip(positions, trades, strict=True):
        if t is None:
            assert p.sold is None
            continue
        assert t.net == bb.trade_return(p)
        assert math.fsum(t.blocks.values()) == pytest.approx(t.net, abs=1e-12)
        if t.how == "close":
            assert abs(t.blocks["residual"]) < 1e-12
        split = t.blocks["industry"] != 0
        assert split == (t.blocks["unknown"] == 0)
        if t.instrument_id in (11, 12):  # alone in its industry, or in none
            assert not split
        assert t.no_signal_close == (
            tool.close_on(_market, _ended, t.instrument_id, t.signal) is None
        )
    assert sum(t is not None and t.blocks["industry"] != 0 for t in trades) > 50
    kept = [t for t in trades if t is not None]
    got = tool.summarize_trades(kept)
    assert math.fsum(got["means"].values()) == pytest.approx(got["net"])
    assert math.fsum(got["loss_means"].values()) == pytest.approx(got["loss_net"])
    assert math.fsum(got["loss_shares"].values()) == pytest.approx(1)
    assert got["losses"] == sum(t.net < 0 for t in kept) == sum(got["worst"].values())


def test_every_block_is_the_index_and_closes_worked_by_hand(traded):
    """The sum alone holds whatever index or industry goes in: they cancel."""

    market, _ended, quote, positions, trades = traded
    days, index = market.panel.sessions, market.panel.index_close
    industry = {**dict.fromkeys(range(1, 6), 1), **dict.fromkeys(range(6, 11), 2)}
    checked = Counter()

    def close(name, s):
        q = quote(name, s)
        return q.close if q is not None and q.tradable else None

    for p, trade in zip(positions, trades, strict=True):
        if trade is None or trade.blocks["industry"] == 0:
            continue
        t, delayed = p.bought - 1, p.how == "delayed"
        end = p.sold - 1 if delayed else p.sold
        returns = {}
        for name in range(1, 12):  # 11 is alone in its industry, 12 in none
            first, final = close(name, t), close(name, end)
            if name in market.panel.listed[days[t]] and first and final:
                returns[name] = final / first - 1
        peers = [
            r for name, r in returns.items()
            if industry.get(name) == industry[p.instrument_id]
            and name != p.instrument_id
        ]  # fmt: skip
        start = close(p.instrument_id, t)
        bought = quote(p.instrument_id, p.bought).open
        sale = quote(p.instrument_id, p.sold)
        sold_at = sale.open if delayed else sale.close
        last = next(c for s in range(end, t, -1) if (c := close(p.instrument_id, s)))
        taiex = index[days[end]] / index[days[t]] - 1
        equal = sum(returns.values()) / len(returns)
        peer = sum(peers) / len(peers)
        gross = sold_at / bought - 1
        assert trade.blocks == pytest.approx(
            {
                "market": taiex,
                "weighting": equal - taiex,
                "industry": peer - equal,
                "stock": last / start - 1 - peer,
                "gap": gross - (sold_at / start - 1),
                "cost": trade.net - gross,
                "unknown": 0,
                "residual": (sold_at - last) / start,
            },
            abs=1e-12,
        )
        checked[p.how] += 1
    assert checked["close"] > 50 and checked["delayed"] >= 1


def test_the_industry_leaves_the_stock_out_and_the_market_needs_an_industry(traded):
    market, ended, _quote, _positions, _trades = traded
    t, end = 25, 30
    days = market.panel.sessions
    span = tool.Span(
        market, ended, tool.industries_on(members_of(market), days[t]), t, end
    )
    returns = {}
    for name in range(1, 12):  # 12 has no industry
        first = tool.close_on(market, ended, name, t)
        final = tool.close_on(market, ended, name, end)
        if first and final:
            returns[name] = final / first - 1
    assert span.returns == pytest.approx(returns)
    assert span.equal == pytest.approx(sum(returns.values()) / len(returns))
    others = [v for k, v in returns.items() if 2 <= k <= 5]
    assert len(others) >= tool.MIN_PEERS
    assert span.peers(1) == pytest.approx(sum(others) / len(others))
    assert span.peers(11) is None and span.peers(12) is None


def test_the_light_close_is_the_engine_s_quote(traded):
    market, ended, quote, _positions, _trades = traded
    for name in range(1, 13):
        for s in range(len(market.panel.sessions)):
            q = quote(name, s)
            expected = q.close if q is not None and q.tradable else None
            assert tool.close_on(market, ended, name, s) == expected


# --- the misses are perf_panel's --------------------------------------------------------------------


def miss_inputs(market):
    pools = {t: [1, 2, 3, 4, 5, 6, 7] for t in range(20, 50)}
    names = {t: [1, 2, 3, 4, 5] for t in pools}
    held = {
        t: {
            i
            for i in names[t]
            if (q := market.quote(i, t + 1)) and q.tradable and not q.locked_up
        }
        for t in pools
    }
    return pools, names, held


@pytest.mark.parametrize("kind", ["short", "hold"])
def test_the_misses_are_perf_panel_s_in_its_order(traded, monkeypatch, kind):
    monkeypatch.setattr(pp, "MISS_TOP", 6)
    market, _ended, _quote, _positions, _trades = traded
    end = len(market.panel.sessions) - 1
    pools, names, held = miss_inputs(market)
    days = [
        sp.ListDay(market.panel.sessions[t], pools[t], {"quant": names[t]}, {})
        for t in pools
    ]
    theirs: list = []
    whole = pp.coverage_and_misses(
        market, days, "quant", 5, end,
        {market.panel.sessions[t]: held[t] for t in pools}, (), kind, {}, theirs,
    )["misses"]  # fmt: skip
    mine: list = []
    got = tool.summarize_misses(
        [
            tool.miss_day(market, d, t, 5, end, held[t], kind, mine)
            for d, t in zip(days, pools)
        ]
    )
    assert mine == theirs
    counts = got["best"]["counts"]
    assert {k: counts[k] for k in pp.MISS_REASONS} == whole["reasons"]
    assert tool.OUTCOMES == ("bought", *pp.MISS_REASONS, "unranked")
    for reason in ("limit_up_at_buy", "not_liquid", "not_in_pool", "cut_by_rank"):
        if reason != "not_in_pool" or kind == "hold":
            assert counts[reason], reason
    # Bought, each reason and unranked are the whole denominator.
    assert got["best"]["total"] == sum(counts.values()) == 6 * len(days)
    assert sum(got["best"]["shares"].values()) == pytest.approx(1)


def test_the_controls_are_the_worst_names_and_every_ranked_name(traded, monkeypatch):
    monkeypatch.setattr(pp, "MISS_TOP", 3)
    market, _ended, _quote, _positions, _trades = traded
    panel, end = market.panel, len(market.panel.sessions) - 1
    pools, names, held = miss_inputs(market)
    seen = Counter()
    for t in pools:
        day = sp.ListDay(panel.sessions[t], pools[t], {"quant": names[t]}, {})
        got = tool.miss_day(market, day, t, 5, end, held[t], "hold", [])
        listed = panel.listed[panel.sessions[t + 1]]
        returns = pp.window_returns(market.quote, listed, t + 1, t + 5)
        liquid = pp.liquid_universe(panel, t, "hold")

        def outcome(i):
            if i in held[t]:
                return "bought"
            bar = market.quote(i, t + 1)
            return pp.miss_reason(i, names[t], pools[t], liquid, bar)

        lowest = sorted(returns, key=returns.get)[:3]
        assert got["worst"] == Counter(outcome(i) for i in lowest)
        assert got["every"] == Counter(outcome(i) for i in returns)
        assert got["no_return"] == len(listed) - len(returns)
        seen[got["worst"] != got["best"]] += 1
    assert seen[True] > 10


def test_fewer_ranked_names_than_ten_are_unknown():
    got = tool.tally([1, 2, 3], {1}, lambda i: "not_liquid", 10)
    assert got == {"bought": 1, "not_liquid": 2, "unranked": 7}


# --- nothing after T moves T's labels -----------------------------------------------------------------


def test_what_comes_after_t_changes_no_industry_and_no_reason():
    t, market = 30, random_market()[0]
    days = market.panel.sessions
    early = [member("S1", "01"), member("S2", "02")]
    late = [member("S1", "10"), member("S2", "10")]
    after = days[t] + timedelta(days=1)
    alone = members_of(market, {DAY0: early})
    both = members_of(market, {DAY0: early, after: late})
    assert tool.industries_on(both, days[t]) == tool.industries_on(alone, days[t])
    assert tool.industries_on(both, after) != tool.industries_on(alone, after)
    assert tool.industries_on(members_of(market, {after: late}), days[t]) == {}

    before = {
        kind: pp.liquid_universe(market.panel, t, kind) for kind in ("short", "hold")
    }
    assert before["hold"] - before["short"]
    for item in market.panel.series.values():
        for at in range(t + 1, len(item.dates)):
            item.volume[at] = 1.0
            item.close[at] *= 3
    for kind, liquid in before.items():
        assert pp.liquid_universe(market.panel, t, kind) == liquid


def test_what_comes_after_t_changes_no_rebuilt_list(copy_db, tmp_path):
    def lists(edit):
        market = portfolio.load_market(copy_db, date(2023, 1, 1), tmp_path / "raw")
        days = [d for d in market.panel.sessions if d in market.panel.index_close]
        if edit:
            for item in market.panel.series.values():
                for at in range(251, len(item.dates)):
                    item.close[at] *= 5
                    item.open[at] *= 0.2
                    item.volume[at] *= 9
        session, engine = bb.orm_session(copy_db)
        try:
            return bb.slim(bb.rebuild_day(market.panel, days, 250, session))
        finally:
            session.close()
            engine.dispose()

    assert lists(True) == lists(False)
    assert lists(False).short or lists(False).candidate


# --- the windows ----------------------------------------------------------------------------------------


def test_a_window_keeps_only_trades_bought_and_sold_inside():
    dates = [DAY0 + timedelta(days=k) for k in range(200)]
    blocks = dict.fromkeys(tool.BLOCKS, 0.0)

    def trade(signal, sold, net):
        return tool.Trade(signal, sold, 1, "close", net, {**blocks, "stock": net})

    # The first session is 10: the first window is sessions 10..69.
    trades = [
        trade(9, 14, -0.1), trade(64, 69, 0.3), trade(65, 70, -9.0), trade(69, 74, -0.2),
    ]  # fmt: skip
    got = tool.windows_of(dates, 10, 5, trades, [])["60"]
    first, second = got["rows"][:2]
    assert (first["start"], first["end"]) == (
        dates[0].isoformat(),
        dates[59].isoformat(),
    )
    assert (first["trades"], first["crossing_trades"]) == (2, 1)
    assert first["net"] == pytest.approx(0.1)
    assert (second["trades"], second["net"]) == (1, -0.2)
    assert got["windows"] == 3 and got["thin"]
    assert got["negative"]["stock"] == 1


# --- the rule written beforehand -----------------------------------------------------------------------------


def passing_cells():
    def group(value):
        return {
            "trades": 100, "unknown_trades": 20,
            "means": dict.fromkeys(tool.BLOCKS, value),
            "loss_shares": dict.fromkeys(tool.BLOCKS, 0.2),
        }  # fmt: skip

    cell = {
        "top5": group(-0.0034),
        "rest_of_pool": group(-0.001),
        "misses": {
            "best": {"shares": dict.fromkeys(tool.OUTCOMES, 0.2)},
            "best_less_worst": dict.fromkeys(tool.OUTCOMES, 0.05),
        },
        "windows": {
            "60": {
                "windows": 20,
                "negative": dict.fromkeys(tool.BLOCKS, 12),
                "positive_difference": dict.fromkeys(tool.OUTCOMES, 12),
            }
        },
    }
    return {
        (s, p, k): copy.deepcopy(cell)
        for s in tool.SEGMENTS for p in tool.POOLS for k in tool.HOLDS
    }  # fmt: skip


def test_the_rule_needs_every_condition():
    assert tool.LOSS_RULE == {
        "mean_at_most": -0.0034, "share_of_loss": 0.20, "window_share": 0.60,
        "unknown_at_most": 0.20,
    }  # fmt: skip
    assert tool.MISS_RULE == {"share": 0.20, "over_worst": 0.05, "window_share": 0.60}
    assert tool.MAIN == {"short_pool": 5, "candidate_pool": 20}

    def stock(edit=lambda cells: None):
        cells = passing_cells()
        edit(cells)
        return tool.judge(cells)["short_pool"]

    assert stock()["losses"]["stock"]["met"]
    assert stock()["misses"]["cut_by_rank"]["met"]

    def breaks(path, value, key=("used", "short_pool", 5), side="losses", name="stock"):
        def edit(cells):
            place = cells[key]
            for step in path[:-1]:
                place = place[step]
            place[path[-1]] = value

        return stock(edit)[side][name]["met"] is False

    assert breaks(("top5", "means", "stock"), -0.0033)
    assert breaks(("top5", "loss_shares", "stock"), 0.19)
    assert breaks(("top5", "unknown_trades"), 21)
    assert breaks(("top5", "means", "stock"), 0.0, key=("used", "short_pool", 20))
    explore = ("explore", "short_pool", 5)
    assert breaks(("windows", "60", "negative", "stock"), 11, key=explore)
    # The used segment's few windows decide nothing.
    assert not breaks(("windows", "60", "negative", "stock"), 0)
    miss = {"side": "misses", "name": "cut_by_rank"}
    assert breaks(("misses", "best", "shares", "cut_by_rank"), 0.19, **miss)
    assert breaks(("misses", "best_less_worst", "cut_by_rank"), 0.049, **miss)
    assert breaks(("misses", "best_less_worst", "cut_by_rank"), None, **miss)
    for key in (("used", "short_pool", 20), ("explore", "short_pool", 10)):
        assert breaks(("misses", "best_less_worst", "cut_by_rank"), 0.0, key, **miss)
    windows = ("windows", "60", "positive_difference", "cut_by_rank")
    assert breaks(windows, 11, explore, **miss)
    assert not breaks(windows, 0, **miss)


def test_the_rest_of_the_pool_says_which_study_the_stock_block_asks_for():
    def following(*rest):
        cells = passing_cells()
        for segment, value in zip(tool.SEGMENTS, rest):
            cells[segment, "short_pool", 5]["rest_of_pool"]["means"]["stock"] = value
        return tool.judge(cells)["short_pool"]["losses"]["stock"]["next"]

    assert following(0.0, 0.0) == tool.STOCK_NEXT["both"]
    assert following(-0.01, -0.0034) == tool.STOCK_NEXT["neither"]
    assert following(0.0, -0.01) == tool.STOCK_NEXT["mixed"]


def test_a_stock_block_worse_in_one_segment_only_opens_nothing():
    cells = passing_cells()
    for cell in cells.values():  # the stock block alone meets the rule
        for name in tool.CAUSES:
            if name != "stock":
                cell["top5"]["means"][name] = 0.0
    assert tool.judge(cells)["open"]["losses"]["cause"] == "stock"
    for pool in tool.POOLS:
        main = cells["used", pool, tool.MAIN[pool]]
        main["rest_of_pool"]["means"]["stock"] = -0.01
    got = tool.judge(cells)
    assert got["short_pool"]["losses"]["stock"]["met"]
    assert got["open"]["losses"] is None


def test_at_most_one_study_opens_on_each_side():
    cells = passing_cells()
    for segment in tool.SEGMENTS:
        cells[segment, "candidate_pool", 20]["top5"]["means"]["gap"] = -0.01
        cells[segment, "candidate_pool", 20]["top5"]["means"]["market"] = -0.5
        differences = cells[segment, "short_pool", 5]["misses"]["best_less_worst"]
        differences["not_in_pool"] = 0.3
    got = tool.judge(cells)["open"]
    assert (got["losses"]["pool"], got["losses"]["cause"]) == ("candidate_pool", "gap")
    assert (got["misses"]["pool"], got["misses"]["cause"]) == (
        "short_pool",
        "not_in_pool",
    )
    for cell in cells.values():
        cell["top5"]["loss_shares"] = dict.fromkeys(tool.BLOCKS, 0.0)
        cell["misses"]["best"]["shares"] = dict.fromkeys(tool.OUTCOMES, 0.0)
    assert tool.judge(cells)["open"] == {"losses": None, "misses": None}


# --- the command on #1604's fixture ------------------------------------------------------------------------------


def command(module, args):
    """``main`` as its own process: loading a market points STOCK_DATA_DIR at
    the database's folder, which the next ``main`` would refuse."""

    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("STOCK_DATA_DIR", "/nowhere")
        return module.main(args)


def write_sums(folder, names):
    lines = [
        f"{hashlib.sha256((folder / n).read_bytes()).hexdigest()}  {n}" for n in names
    ]
    (folder / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8")


def members_file(path, day, symbols, code="01"):
    label = im.GROUP_LABELS[im.TWSE][code]
    rows = [
        [day, im.TWSE, code, "水泥工業", label, im.group_id(label), s, "", False]
        for s in symbols
    ]
    path.write_bytes(im.table_bytes(rows, day[:7], day[:7]))
    return path


@pytest.fixture(scope="module")
def evidence(copy_db, tmp_path_factory):
    """#1697's grid and #1842's lists of the fixture, made by their own tools."""

    root = tmp_path_factory.mktemp("evidence")
    research = lib._load("backtest_research")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(research, "daily_window_problem", lambda now: None)
        first = base.trading_days(base.SESSIONS)[240].isoformat()
        args = ["--db", str(copy_db), "--min-free-gb", "0", "--first", first]
        assert command(hg, [*args, "--out", str(root / "1697" / "run")]) == 0
        assert (
            command(
                ec, [*args, "--out", str(root / "1842" / "run1"), "--segment", "used"]
            )
            == 0
        )
    write_sums(root / "1697", ["run/grid.csv", "run/rolling.csv", "run/tables.json"])
    write_sums(root / "1842", ["run1/lists/explore.json", "run1/lists/used.json"])
    four = ["1101", "1102", "1103", "1104"]
    members_file(root / "members.json", "2024-09-30", four)
    members_file(root / "later.json", "2024-10-31", four)
    return root


@pytest.fixture
def arguments(evidence, copy_db, tmp_path, monkeypatch):
    research = lib._load("backtest_research")
    monkeypatch.setattr(research, "daily_window_problem", lambda now: None)
    members = evidence / "members.json"
    digest = hashlib.sha256(members.read_bytes()).hexdigest()
    monkeypatch.setattr(ms, "MEMBERS_SHA256", digest)
    later = evidence / "later.json"
    digest = hashlib.sha256(later.read_bytes()).hexdigest()
    monkeypatch.setattr(tool, "MEMBERS_LATER_SHA256", digest)
    return [
        "--db", str(copy_db), "--min-free-gb", "0", "--members", str(members),
        "--members-later", str(later),
        "--lists", str(evidence / "1842"), "--evidence", str(evidence / "1697"),
    ]  # fmt: skip


def test_the_command_keeps_cells_repeats_itself_and_writes_the_report(
    arguments, copy_db, tmp_path
):
    before = hashlib.sha256(copy_db.read_bytes()).hexdigest()
    first, second = tmp_path / "a", tmp_path / "b"
    one = ["--segment", "used", "--pool", "short_pool", "--hold", "5"]
    assert command(tool, [*arguments, "--out", str(first), *one]) == 0
    path = first / "cells" / "used-short_pool-5.json"
    stamp = path.stat().st_mtime_ns
    assert command(tool, [*arguments, "--out", str(first)]) == 0
    assert path.stat().st_mtime_ns == stamp  # kept
    assert command(tool, [*arguments, "--out", str(second)]) == 0
    names = sorted(
        str(p.relative_to(first)) for p in first.rglob("*")
        if p.is_file() and p.name != "timings.json" and "raw" not in p.parts
    )  # fmt: skip
    assert len(names) == 6 * 3  # the fixture is all in the used segment
    for name in names:
        assert (first / name).read_bytes() == (second / name).read_bytes(), name
    assert hashlib.sha256(copy_db.read_bytes()).hexdigest() == before

    for path in sorted((first / "cells").iterdir()):
        cell = json.loads(path.read_text(encoding="utf-8"))
        assert cell["baseline_check"] == "same" and cell["thin"] is True
        assert cell["top5"]["trades"] > 0
        m = cell["misses"]["best"]
        assert (
            sum(m["counts"].values()) == m["total"] == 10 * cell["samples"]["matured"]
        )
        assert m["counts"]["unranked"] >= 6 * cell["samples"]["matured"]  # 4 stocks
        with (first / "trades" / f"{path.stem}.csv").open(encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        assert len(rows) == cell["top5"]["trades"] + cell["duplicates_left_out"]
        for row in rows:
            assert sum(float(row[b]) for b in tool.BLOCKS) == pytest.approx(
                float(row["net"]), abs=1e-7
            )

    # The other segment's six cells, only to have a whole report to read.
    assert not (first / "summary.md").exists()
    for path in list((first / "cells").iterdir()):
        cell = json.loads(path.read_text(encoding="utf-8"))
        ec.write_json(
            path.with_name(path.name.replace("used-", "explore-")),
            {**cell, "segment": "explore"},
        )
    assert tool.report(first, cell["source"]) is True
    text = (first / "summary.md").read_text(encoding="utf-8")
    assert f"**{tool.LABEL}。**" in text and "產業未知" in text and "樣本不足" in text
    for word in ("勝出", "策略有效"):
        assert word not in text
    assert {"losses.csv", "misses.csv", "verdicts.json"} <= {
        p.name for p in first.iterdir()
    }


def test_a_database_without_side_files_is_read_on_a_read_only_mount(
    arguments, copy_db, tmp_path, read_only_dir
):
    folder = tmp_path / "volume"
    folder.mkdir()
    db = folder / "stock.db"
    shutil.copy(copy_db, db)
    con = sqlite3.connect(db)
    con.execute("pragma journal_mode=wal")
    con.close()  # the last connection takes the -wal and -shm along
    read_only_dir(folder)
    with pytest.raises(sqlite3.OperationalError):
        sqlite3.connect(f"file:{db}?mode=ro", uri=True).execute(
            "select 1 from instruments"
        )
    one = ["--segment", "used", "--pool", "short_pool", "--hold", "5"]
    args = [*arguments, "--db", str(db), "--out", str(tmp_path / "out"), *one]
    assert command(tool, args) == 0
    assert (tmp_path / "out" / "cells" / "used-short_pool-5.json").is_file()


def test_a_baseline_unlike_1697_stops_the_cell(arguments, evidence, tmp_path):
    folder = tmp_path / "1697"
    shutil.copytree(evidence / "1697", folder)
    path = folder / "run" / "tables.json"
    tables = json.loads(path.read_text(encoding="utf-8"))
    cell = tables["segments"]["used"]["pools"]["short_pool"]["10"]
    cell["top5"]["all"]["return"] += 1e-12
    path.write_text(json.dumps(tables), encoding="utf-8")
    write_sums(folder, ["run/grid.csv", "run/rolling.csv", "run/tables.json"])
    out = tmp_path / "out"
    args = [*arguments, "--evidence", str(folder), "--out", str(out)]
    code = command(tool, [*args, "--pool", "short_pool", "--hold", "10"])
    assert code == 3
    stored = json.loads((out / "cells" / "used-short_pool-10.json").read_text("utf-8"))
    assert stored["baseline_check"] == "different"
    assert "top5" not in stored and "misses" not in stored
    assert not (out / "trades").exists()
    # Kept without --force, it still stops the caller and there is no report.
    assert command(tool, [*args, "--pool", "short_pool", "--hold", "10"]) == 3
    assert command(tool, args) == 3
    assert len(list((out / "cells").iterdir())) == 6
    assert not (out / "summary.md").exists()
    # Asked for again, it stops the run: no other pool or segment is computed.
    again = tmp_path / "again"
    args = [*arguments, "--evidence", str(folder), "--out", str(again)]
    assert command(tool, [*args, "--hold", "10"]) == 3
    assert [p.name for p in (again / "cells").iterdir()] == ["used-short_pool-10.json"]


def test_changed_lists_are_not_read(evidence, tmp_path):
    folder = tmp_path / "1842"
    shutil.copytree(evidence / "1842", folder)
    path = folder / "run1" / "lists" / "used.json"
    path.write_text(path.read_text("utf-8") + " ", encoding="utf-8")
    with pytest.raises(tool.AttributionError, match="sha256 differs"):
        tool.verify_lists(folder)
    write_sums(folder, ["run1/lists/used.json"])
    with pytest.raises(tool.AttributionError, match="does not list"):
        tool.verify_lists(folder)


def test_the_validation_segment_cannot_be_asked_for_nor_read(evidence, tmp_path):
    required = ["--db", "x", "--out", "o", "--lists", "l"]
    with pytest.raises(SystemExit):
        tool._parser().parse_args([*required, "--segment", "validation"])
    folder = tmp_path / "1842"
    shutil.copytree(evidence / "1842", folder)
    path = folder / "run1" / "lists" / "used.json"
    stored = json.loads(path.read_text("utf-8"))
    stored["days"].insert(0, ["2020-01-02", [1], [1]])
    path.write_text(json.dumps(stored), encoding="utf-8")
    with pytest.raises(tool.AttributionError, match="another segment"):
        tool.load_days(folder, "used")


def test_the_command_refuses_production_and_another_member_table(
    arguments, copy_db, tmp_path, monkeypatch, capsys
):
    args = [*arguments, "--out", str(tmp_path / "o")]
    monkeypatch.setattr(ms, "MEMBERS_SHA256", "0" * 64)
    assert command(tool, args) == 2
    assert "sha256" in json.loads(capsys.readouterr().out)["refused"][0]
    monkeypatch.setenv("STOCK_DATA_DIR", str(copy_db.parent))
    assert tool.main(args) == 2


def test_the_later_members_are_pinned_and_follow_the_first_table(
    evidence, tmp_path, monkeypatch
):
    later = members_file(tmp_path / "later.json", "2024-10-31", ["1101"])
    monkeypatch.setattr(tool, "MEMBERS_LATER_SHA256", None)
    assert tool.later_problems(None) == []
    assert "sha256" in tool.later_problems(later)[0]
    digest = hashlib.sha256(later.read_bytes()).hexdigest()
    monkeypatch.setattr(tool, "MEMBERS_LATER_SHA256", digest)
    assert tool.later_problems(later) == []
    assert "does not exist" in tool.later_problems(None)[0]  # pinned: required
    end = date(2025, 1, 1)
    got = tool.read_snapshots(evidence / "members.json", later, end)
    assert list(got) == [date(2024, 9, 30), date(2024, 10, 31)]
    again = members_file(tmp_path / "again.json", "2024-09-30", ["1101"])
    with pytest.raises(tool.AttributionError, match="already"):
        tool.read_snapshots(evidence / "members.json", again, end)


def test_the_definitions_are_pinned():
    assert tool.definitions_sha256() == DEFINITIONS_SHA256
