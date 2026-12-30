"""#1985: several frozen strategies together (tools/research/strategy_stack.py)."""

from __future__ import annotations

import csv
import math
import random
import sys
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "research"))

import portfolio_research as pr  # noqa: E402
import strategy_stack as tool  # noqa: E402

DEFINITIONS_SHA256 = "3dfad40e2a7a3ba369ee87bed6e244f7a91df825313f5a858bf0330bd2aa488c"
DAY = [date(2020, 1, 1) + timedelta(days=n) for n in range(200)]


def trade(symbol, bought, due=None, sold=None, net=0.0, exchange="TWSE", cost=1.0):
    return tool.Trade(
        exchange,
        symbol,
        DAY[bought],
        None if due is None else DAY[due],
        None if sold is None else DAY[sold],
        cost,
        None if sold is None else cost * (1.0 + net),
    )


def curve(returns):
    out, level = [], 1.0
    for value in returns:
        level *= 1.0 + value
        out.append(level)
    return out


def run_of(trades=(), picks=None, returns=None, population=None, days=30):
    returns = returns or [0.0] * days
    return tool.Run(
        DAY[: len(returns)],
        curve(returns),
        curve(population or [0.0] * len(returns)),
        [100.0] * len(returns),
        list(trades),
        {DAY[at]: frozenset(names) for at, names in (picks or {}).items()},
    )


def five(**changes):
    runs = {key: run_of([trade("0000", 0)]) for key in tool.KEYS}
    runs.update(changes)
    return runs


# --- A ------------------------------------------------------------------------------


def test_the_stack_is_the_equal_weight_mean_and_starts_with_the_last_first_buy():
    gains = {"H2": 0.05, "X4": 0.0, "F2": -0.01, "P2": 0.02, "A1": 0.04}
    runs = {
        key: run_of(
            [trade("0000", 2 if key == "X4" else 0)],
            returns=[gain] * 5,
            population=[gain / 2] * 5,
        )
        for key, gain in gains.items()
    }
    dates, combined = tool.stack(runs)
    assert dates == DAY[2:5]
    assert combined["returns"] == pytest.approx([0.02] * 3)  # (5 + 0 − 1 + 2 + 4) ÷ 5
    assert combined["benchmark"] == pytest.approx([0.01] * 3)


def test_the_main_used_window_stops_before_the_broken_lists():
    segment, until = tool.WINDOWS["used"]
    assert (segment, until) == ("used", date(2026, 8, 14))
    assert until < tool.GAP_FROM <= tool.WINDOWS["used_full"][1]
    runs = five(X4=run_of([trade("0000", 3)]))
    dates, combined = tool.stack(runs, DAY[7])
    assert dates == DAY[3:8] == tool.window_of(runs, DAY[7])
    assert len(combined["returns"]) == 5
    # a buy after the last session is out, one before keeps its later sale
    runs["H2"].trades += [trade("1", 7, 12, 12, net=0.2), trade("2", 8, 12, 12)]
    found = [b.trade for b in tool.buys_of(runs, dates) if b.key == "H2"]
    assert [t.symbol for t in found] == ["1"]
    assert pr.paid_return(found[0]) == pytest.approx(0.2)


def test_the_mean_excess_of_the_stack_is_the_fives_mean():
    runs = {
        key: run_of([trade("0000", 0)], returns=[0.01 * n, -0.01] * 12)
        for n, key in enumerate(tool.KEYS)
    }
    dates, combined = tool.stack(runs)
    found = tool.side_by_side(dates, combined, runs)
    assert found["mean_excess"] == pytest.approx(
        found["curves"]["C1"]["excess"]["mean"]
    )


def test_a_window_needs_its_20_sessions_and_a_tie_is_not_a_win():
    returns = [0.0] * 19 + [0.10, -0.50]
    assert tool.compounded(returns) == pytest.approx([0.10, 1.1 * 0.5 - 1.0])
    assert tool.compounded([0.01] * 19) == []
    assert tool.compounded([0.01] * 20) == pytest.approx([1.01**20 - 1.0])
    assert tool.wins(returns, [0.0] * 21) == [1, 0]
    assert tool.wins([0.0] * 20, [0.0] * 20) == [0]


def test_the_gap_is_the_stacks_win_rate_less_the_mean_of_the_fives():
    up, down = [0.01] * 24, [-0.01] * 24
    runs = {
        key: run_of([trade("0000", 0)], returns=up if key in ("H2", "X4") else down)
        for key in tool.KEYS
    }
    dates, combined = tool.stack(runs)
    found = tool.side_by_side(dates, combined, runs)
    assert found["windows"] == 5
    assert found["curves"]["C1"]["win_rate"] == 0.0  # −0.2 % a day
    assert found["mean_win_rate"] == pytest.approx(0.4)
    assert found["gap"]["main"]["mean"] == pytest.approx(-0.4)
    assert found["together"]["windows_by_losers"] == [0, 0, 0, 5, 0, 0]


def test_the_shifted_control_keeps_each_rate_and_repeats_itself(monkeypatch):
    monkeypatch.setattr(tool, "SHIFTS", 400)
    same = [1] * 10 + [0] * 30
    found = tool.together([same] * 5)
    assert found["many"] == 0.25
    assert found["shifted_mean"] < 0.1
    assert found["shifted_at_least"] < 0.05
    assert found == tool.together([same] * 5)


def test_the_names_held_count_a_stock_once():
    runs = five(
        H2=run_of([trade("1", 0, 2, 2), trade("1", 1), trade("2", 1)], days=4),
        X4=run_of([trade("2", 0)], days=4),
        **{key: run_of([trade("9", 3)], days=4) for key in ("F2", "P2", "A1")},
    )
    held = tool.names_held(runs, DAY[:4])
    assert held["H2"] == pytest.approx((1 + 2 + 2 + 2) / 4)
    assert held["C1"] == pytest.approx((2 + 2 + 2 + 3) / 4)


def test_a_needs_both_segments_and_a_drawdown_no_deeper():
    def one(gap, drawdown):
        return {
            "gap": {"main": {"mean": gap}},
            "curves": {"C1": {"max_drawdown": drawdown}},
            "median_drawdown": -0.20,
        }

    good = one(0.05, -0.20)
    assert tool.conclude_a(good, good) == "propose"
    for bad in (one(0.049, -0.10), one(0.20, -0.21)):
        assert tool.conclude_a(good, bad) == "keep"
        assert tool.conclude_a(bad, good) == "keep"


# --- B: what was known at T's close ------------------------------------------------------


def labels(runs, at=11):
    """H2 buys 2330 at the open of session ``at``, so T is the one before."""

    runs["H2"].trades.append(trade("2330", at))
    found = [b for b in tool.buys_of(runs, DAY[1:30]) if b.key == "H2"]
    return next(
        b for b in found if b.trade.symbol == "2330" and b.trade.bought == DAY[at]
    )


@pytest.mark.parametrize(
    "other, held, listed",
    [
        (run_of([trade("2330", 10)]), True, False),  # bought on T
        (run_of([trade("2330", 11)]), False, False),  # only on T+1
        (run_of([trade("2330", 3, 10, 10)]), False, False),  # sold at T's close
        (run_of([trade("2330", 3, 10, 11)]), True, False),  # its sale held to T+1
        (run_of([trade("2330", 3, 9, 9)]), False, False),
        (run_of(picks={10: ["2330"]}), False, True),  # listed on T's evening
        (run_of(picks={11: ["2330"]}), False, False),  # on T+1's
        (run_of(picks={9: ["2330"]}), False, False),  # on T−1's, not bought
        (run_of([trade("2330", 5, exchange="TPEx")]), True, False),
    ],
)
def test_resonance_reads_only_what_is_known_after_the_close_of_t(other, held, listed):
    buy = labels(five(X4=other))
    assert (buy.held, buy.listed) == (held, listed)
    assert buy.shared is (held or listed)


def test_the_same_code_on_the_other_exchange_is_marked():
    assert labels(five(X4=run_of([trade("2330", 5, exchange="TPEx")]))).moved
    assert not labels(five(X4=run_of([trade("2330", 5)]))).moved


def test_a_strategys_own_holding_and_list_are_not_resonance():
    mine = run_of([trade("2330", 4), trade("2330", 9)], picks={10: ["2330"]})
    assert not labels(five(H2=mine)).shared


# --- B: the difference ----------------------------------------------------------------------


def test_the_difference_stays_inside_a_strategys_day():
    rows = [
        ("H2", DAY[0], True, 0.10), ("H2", DAY[0], False, 0.04),  # +6, weight 1/2
        ("X4", DAY[0], True, 0.50),  # no one to compare with
        ("H2", DAY[2], True, 0.00), ("H2", DAY[2], True, 0.02),
        ("H2", DAY[2], False, 0.03), ("H2", DAY[2], False, 0.05),  # −3, weight 1
    ]  # fmt: skip
    mean, series = tool.difference(rows, DAY[:3])
    assert mean == pytest.approx((0.5 * 0.06 + 1.0 * -0.03) / 1.5)
    assert math.fsum(series) / 3 == pytest.approx(mean)
    assert series[1] == pytest.approx(mean)
    assert tool.difference(rows[2:3], DAY[:3]) == (None, [])


def test_one_against_three_weighs_three_quarters():
    rows = [("H2", DAY[0], True, 0.10)]
    rows += [("H2", DAY[0], False, net) for net in (0.0, 0.03, 0.03)]  # +8, 3/4
    rows += [("H2", DAY[1], True, 0.0), ("H2", DAY[1], False, 0.04)]  # −4, 1/2
    mean, _ = tool.difference(rows, DAY[:2])
    assert mean == pytest.approx((0.75 * 0.08 + 0.5 * -0.04) / 1.25)


def test_not_due_is_left_out_and_overdue_takes_the_last_close():
    late = trade("5", 1, due=5)
    buys = [
        tool.Buy("H2", trade("1", 1, 5, 5, net=0.10), True, False, False),
        tool.Buy("H2", trade("2", 1, 5, 7, net=0.02), False, True, False),
        tool.Buy("H2", trade("3", 1, 5, 5, net=0.01), False, False, False),
        tool.Buy("H2", late, False, False, False),
        tool.Buy("H2", trade("4", 9), True, False, False),  # not due
    ]
    found = tool.resonance(buys, DAY[:10], {late: -0.03})
    assert found["main"]["difference"] == pytest.approx(0.06 - (0.01 - 0.03) / 2)
    assert found["main"]["shared"]["trades"] == 2
    assert found["main"]["alone"] == {
        "trades": 2, "net": pytest.approx(-0.01), "win_rate": 0.5,
    }  # fmt: skip
    assert found["overdue_left_out"] == pytest.approx(0.06 - 0.01)
    assert found["overdue_lost"] == pytest.approx(0.06 - (0.01 - 1.0) / 2)
    assert found["days"] == 2


def test_the_main_difference_leaves_out_p2_and_a1():
    buys = [
        tool.Buy(key, trade(s, 1, 5, 5, net=net), kind, False, False)
        for key in ("H2", "P2")
        for s, net, kind in (("1", 0.10 if key == "H2" else 0.9, True), ("2", 0.0, False))
    ]  # fmt: skip
    found = tool.resonance(buys, DAY[:10], {})
    assert found["main"]["difference"] == pytest.approx(0.10)
    assert found["P2"]["difference"] == pytest.approx(0.9)
    assert "interval" not in found["P2"]


def test_the_last_worth_is_the_last_tradable_close_less_the_sale():
    quotes = {
        1: pr.Quote(100.0, 101.0, True),
        2: pr.Quote(90.0, 80.0, True),
        3: pr.Quote(80.0, 80.0, False),
        5: pr.Quote(500.0, 500.0, True),  # after the segment's end
    }
    panel = SimpleNamespace(
        sessions=DAY[:6], symbols={7: ("TPEx", "1", ""), 8: ("TWSE", "1", "")}
    )
    ctx = SimpleNamespace(
        market=SimpleNamespace(panel=panel),
        quote=lambda i, s: quotes.get(s) if i == 8 else None,
    )
    late = trade("1", 1, due=3)
    expected = pr.sale_proceeds(pr.buy_units(1.0, 100.0), 80.0) - 1.0
    assert tool.last_worth(ctx, late, DAY[4]) == pytest.approx(expected)
    with pytest.raises(tool.StackError):
        tool.last_worth(ctx, trade("2", 1, due=3), DAY[4])


def test_b_follows_the_approved_table():
    def side(mean, low, high):
        return {
            "difference": mean,
            "interval": {k: {"low": low, "high": high} for k in ("main", "wide")},
        }

    strong = side(0.010, 0.002, 0.018)
    assert tool.conclude_b(strong, side(0.004, -1, 1)) == "register"
    assert tool.conclude_b(strong, side(0.003, -1, 1)) == "unclear"
    assert tool.conclude_b(side(0.01, -0.001, 0.02), strong) == "unclear"
    small = side(0.001, -0.050, 0.0033)
    assert tool.conclude_b(small, side(0.003, -1, 1)) == "no_ranking"
    assert tool.conclude_b(small, side(0.004, -1, 1)) == "unclear"


@pytest.mark.parametrize("other", ["main", "wide"])
def test_b_needs_both_block_lengths(other):
    def side(mean, one, two):
        first = "wide" if other == "main" else "main"
        return {
            "difference": mean,
            "interval": {
                first: dict(zip(("low", "high"), one)),
                other: dict(zip(("low", "high"), two)),
            },
        }

    used = {"difference": 0.004}
    assert tool.conclude_b(side(0.01, (0.002, 0.018), (0.001, 0.019)), used) == (
        "register"
    )
    assert tool.conclude_b(side(0.01, (0.002, 0.018), (-0.001, 0.021)), used) == (
        "unclear"
    )
    used = {"difference": 0.0}
    assert tool.conclude_b(side(0.0, (-0.002, 0.002), (-0.003, 0.003)), used) == (
        "no_ranking"
    )
    assert tool.conclude_b(side(0.0, (-0.002, 0.002), (-0.004, 0.004)), used) == (
        "unclear"
    )


# --- what stops a run ---------------------------------------------------------------------------


def stored(folder: Path, cost="1.0", sold="2020-01-03"):
    folder.mkdir(parents=True)
    (folder / "equity.csv").write_text(
        "date,X2,population,taiex_close\n2020-01-02,1.01,1.0,100.5\n"
        "2020-01-03,1.02,1.0,\n"
    )
    (folder / "picks.csv").write_text(
        "signal_date,rank,exchange,symbol,high_gap_240,tie\n2020-01-01,1,TWSE,1,0,a\n"
    )
    (folder / "trades.csv").write_text(
        "account,exchange,symbol,bought,due,sold,how,cost,proceeds\n"
        f"0,TWSE,1,2020-01-02,2020-01-03,{sold},close,{cost},1.1\n"
        "0,TWSE,2,2020-01-02,,,unsold,0.0000000000,\n"
    )
    return folder


def test_a_stored_run_is_read_without_the_buy_that_had_no_cash(tmp_path):
    found = tool.read_run(stored(tmp_path / "a"), "X2", True)
    assert [t.symbol for t in found.trades] == ["1"]
    assert pr.paid_return(found.trades[0]) == pytest.approx(0.1)
    assert found.taiex == [100.5, None]
    assert found.picks == {date(2020, 1, 1): frozenset({"1"})}


def test_the_inventory_keeps_no_number(tmp_path):
    found = tool.read_run(stored(tmp_path / "a"), "X2", False)
    assert (found.equity, found.population, found.taiex) == ([], [], [])
    assert all(t.proceeds is None and t.cost == 1.0 for t in found.trades)
    panel = SimpleNamespace(
        sessions=DAY[:3], symbols={1: ("TWSE", "1", "")}, index_close={DAY[1]: 9.0}
    )
    result = {
        "_dates": DAY[1:3],
        "_equity": ([1.5, 1.6], [1.0, 1.0]),
        "_positions": [pr.Position(0, 1, 1.0, 1, 5, 0.25, 1.0, 2, 0.5, "close")],
        "_rows": [{"signal_date": "2020-01-01", "rank": 1, "exchange": "TWSE",
                   "symbol": "1", "x": 2}],
    }  # fmt: skip
    tool.write_run(tmp_path / "names", "X2", result, panel, False)
    text = "".join(p.read_text() for p in (tmp_path / "names").iterdir())
    assert "1.5" not in text and "0.25" not in text and "0.5" not in text
    tool.write_run(tmp_path / "all", "X2", result, panel, True)
    with (tmp_path / "all" / "trades.csv").open() as handle:
        row = next(csv.DictReader(handle))
    assert (row["due"], row["cost"], row["proceeds"]) == (
        "", "0.2500000000", "0.5000000000",
    )  # fmt: skip


def test_another_h2_stops_and_the_inventory_compares_names_only(tmp_path):
    a = stored(tmp_path / "a")
    assert tool.same_h2(a, stored(tmp_path / "b"), True) == []
    other = stored(tmp_path / "c", cost="0.9")
    assert tool.same_h2(a, other, False) == []
    assert "trades.csv: 1 rows differ" in tool.same_h2(a, other, True)[0]
    assert tool.same_h2(a, stored(tmp_path / "d", sold=""), False)


def test_a_stored_file_that_changed_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(tool, "FILES", {"x.csv": "0" * 64})
    with pytest.raises(tool.StackError, match="missing"):
        tool.verify_files(tmp_path)
    (tmp_path / "x.csv").write_text("other")
    with pytest.raises(tool.StackError, match="not the stored file"):
        tool.verify_files(tmp_path)


def test_the_published_c1_must_come_out_again():
    runs = {
        key: run_of([trade("0000", 0)], returns=[0.01 * n, -0.02, 0.01])
        for n, key in enumerate(tool.KEYS)
    }
    dates, combined = tool.stack(runs)
    listed = tool.fw.combo_listed(combined, list(tool.KEYS))
    mine, other = combined["returns"], combined["benchmark"]
    published = {
        "segment": "探索段",
        "window": [DAY[0].isoformat(), DAY[2].isoformat()],
        "days": 3,
        "combo": {
            "excess": pr.excess_metrics([a - b for a, b in zip(mine, other)]),
            "curve": pr.curve_metrics(mine, [0.0], [0.0]),
            "underwater_days": tool.fw.underwater_days(mine),
            "benchmark_curve": pr.curve_metrics(other, [0.0], [0.0]),
            "benchmark_underwater_days": 0,
        },
        "components": listed["parts"],
        "pairs": listed["pairs"],
    }
    tool.same_as_1316(dates, combined, [published])
    published["combo"]["excess"]["t"] += 1e-9
    with pytest.raises(tool.StackError, match="combo/excess/t"):
        tool.same_as_1316(dates, combined, [published])


def test_the_sources_are_the_frozen_ones(tmp_path, monkeypatch):
    for key in tool.KEYS:
        assert tool.fw.source_problems(key) == []
        entry = tool.fw.WATCHES[key]
        for issue, _, _, stage in (tool.STORED[key], tool.USED_H2):
            folder = tmp_path / issue / stage
            folder.mkdir(parents=True, exist_ok=True)
            if issue != "864" or key == "H2":
                tool.ec.write_json(
                    folder / "explore.json",
                    {"version": entry["source_version"],
                     "definitions_sha256": entry["definitions_sha256"]},
                )  # fmt: skip
    tool.verify_definitions(tmp_path)
    tool.ec.write_json(
        tmp_path / "944/exploration/explore.json",
        {"version": 1, "definitions_sha256": "x"},
    )
    with pytest.raises(tool.StackError, match="F2: 944/exploration"):
        tool.verify_definitions(tmp_path)
    monkeypatch.setitem(tool.fw.WATCHES["P2"], "definitions_sha256", "x")
    with pytest.raises(tool.StackError, match="round15_research's"):
        tool.verify_definitions(tmp_path)


def test_every_used_run_is_the_source_tools_own(monkeypatch, tmp_path):
    """No gate, no ledger: ``run_one`` on ``USED``, H2 checked before the next."""

    asked, checked = [], []

    def ask(ctx, db, code, segment):
        asked.append((code, segment))
        return {"_dates": [], "_equity": ([], []), "_positions": [], "_rows": []}

    panel = SimpleNamespace(sessions=DAY, symbols={}, index_close={})
    ctx = tool.er.Context(SimpleNamespace(panel=panel))
    monkeypatch.setattr(tool.er, "load_context", lambda *a, **k: ctx)
    monkeypatch.setattr(tool.fw, "round15_context", lambda *a: ctx)
    for source in (tool.r10, tool.r17):
        monkeypatch.setattr(source, "load", lambda *a: ctx)
    for source in (tool.er, tool.r10, tool.r15, tool.r17):
        monkeypatch.setattr(source, "run_one", ask)
        monkeypatch.setattr(source, "run_validation", None)
    for name in ("write_ledger", "read_ledger", "ledger_path"):
        monkeypatch.setattr(tool.er, name, None)
    tool.run_used(
        tmp_path / "db", tmp_path / "out", True, lambda text: None,
        lambda folder: checked.append((folder.name, len(asked))),
    )  # fmt: skip
    assert asked == [(c, "used") for c in ("X2", "X4", "F2", "P2", "A1")]
    assert checked == [("H2", 1)]


def test_the_same_bars_are_loaded_once_and_one_panel_is_kept(monkeypatch):
    asked = []

    def load(*args):
        asked.append(args)
        return tool.er.Context(SimpleNamespace(name=args))

    monkeypatch.setattr(tool.er, "load_context", load)
    with tool.one_panel():
        first = tool.er.load_context("db", 1)
        first.cache["x", 1, 1] = 2.0
        again = tool.er.load_context("db", 1)
        assert again.market is first.market and again.cache == {}
        tool.er.load_context("db", 2)
        tool.er.load_context("db", 1)
    assert asked == [("db", 1), ("db", 2), ("db", 1)]
    assert tool.er.load_context is load


# --- the whole run on made-up returns --------------------------------------------------


def weekdays(first, last):
    days = (first + timedelta(days=n) for n in range((last - first).days + 1))
    return [day for day in days if day.weekday() < 5]


def made_up(folder, column, days, seed):
    """A stored run: one buy a day of a few names, sold 20 sessions later,
    one never sold."""

    rng = random.Random(seed)
    rows, level, base = [], 1.0, 1.0
    for day in days:
        level *= 1.0 + rng.gauss(0.0005, 0.01)
        base *= 1.0 + rng.gauss(0.0, 0.01)
        rows.append([day, f"{level:.8f}", f"{base:.8f}", 100.0 + rng.random()])
    tool.mg.write_rows(
        folder / "equity.csv", ["date", column, "population", "taiex_close"], rows
    )
    picks, trades = [], []
    for at, day in enumerate(days[:-1]):
        for name in rng.sample(range(1000, 1400), 4):
            picks.append([day, 1, "TWSE", name])
            due = days[at + 21] if at + 21 < len(days) else ""
            stuck = at == 30 and name == picks[-1][3]
            sold = "" if stuck or not due else due
            trades.append(
                [0, "TWSE", name, days[at + 1], due, sold, "close", "0.1000000000",
                 f"{0.1 * (1 + rng.gauss(0, 0.1)):.10f}" if sold else ""]
            )  # fmt: skip
    tool.mg.write_rows(
        folder / "picks.csv", ["signal_date", "rank", "exchange", "symbol"], picks
    )
    names = ["account", "exchange", "symbol", "bought", "due", "sold", "how", "cost",
             "proceeds"]  # fmt: skip
    tool.mg.write_rows(folder / "trades.csv", names, trades)


@pytest.fixture
def made(tmp_path, monkeypatch):
    source = tmp_path / "source"
    for n, (issue, folder, column, _) in enumerate(tool.STORED.values()):
        days = weekdays(date(2019, 1, 2), date(2019, 12, 31))
        made_up(source / issue / folder, column, days, n)
    tool.ec.write_json(source / tool.PUBLISHED, [])

    def used(db, out, money, lap, first_check):
        days = weekdays(date(2025, 8, 1), date(2026, 11, 13))
        for n, key in enumerate(tool.KEYS):
            made_up(out / "used" / key, tool.fw.WATCHES[key]["code"], days, 10 + n)

    monkeypatch.setattr(tool, "SHIFTS", 200)
    monkeypatch.setattr(tool, "run_used", used)
    monkeypatch.setattr(tool, "last_worth", lambda ctx, trade, end: -0.5)
    monkeypatch.setattr(tool, "same_as_1316", lambda *a: None)
    monkeypatch.setattr(tool, "verify_files", lambda s: {})
    monkeypatch.setattr(tool, "verify_definitions", lambda s: None)
    monkeypatch.setattr(
        tool.pr, "copy_facts", lambda db: {"latest": "2026-11-13", "alembic": "x"}
    )
    return source


def test_the_whole_run_writes_the_report_and_repeats_itself(made, tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    result = tool.run(tmp_path / "db", made, a, True)
    tool.run(tmp_path / "db", made, b, True)
    files = sorted(p.relative_to(a) for p in a.rglob("*") if p.is_file())
    for name in files:
        if name.name != "timings.json":
            assert (a / name).read_bytes() == (b / name).read_bytes(), name
    assert set(result["conclusions"]) == {"A", "B", "A_full", "B_full"}
    main, full = (result["side_by_side"][w] for w in ("used", "used_full"))
    assert main["last"] == date(2026, 8, 14) and full["last"] == date(2026, 11, 13)
    assert result["resonance"]["used"]["last_buy_day"] == date(2026, 8, 14)
    text = (a / "summary.md").read_text(encoding="utf-8")
    for part in ("勝率和平均多賺分開看", "已用段全段（只列）", "21.6%", "共振每筆"):
        assert part in text


def test_the_main_conclusion_reads_the_main_window(made, tmp_path, monkeypatch):
    real_a, real_b = tool.side_by_side, tool.resonance

    def side_by_side(dates, combined, runs):
        return {**real_a(dates, combined, runs), "last": dates[-1]}

    def resonance(buys, dates, worth):
        found = real_b(buys, dates, worth)
        found["main"]["window_end"] = dates[-1]
        return found

    monkeypatch.setattr(tool, "side_by_side", side_by_side)
    monkeypatch.setattr(tool, "resonance", resonance)
    monkeypatch.setattr(tool, "write_report", lambda *a: None)
    monkeypatch.setattr(tool, "conclude_a", lambda e, u: f"{e['last']} {u['last']}")
    monkeypatch.setattr(
        tool, "conclude_b", lambda e, u: f"{e['window_end']} {u['window_end']}"
    )
    found = tool.run(tmp_path / "db", made, tmp_path / "a", True)["conclusions"]
    assert found["A"] == found["B"] == "2019-12-31 2026-08-14"
    assert found["A_full"] == found["B_full"] == "2019-12-31 2026-11-13"


def test_a_run_that_does_not_check_out_stops_before_any_result(
    made, tmp_path, monkeypatch
):
    def refuse(*args):
        raise tool.StackError("not #1316's")

    def used(db, out, money, lap, first_check):
        first_check(out / "used/H2")

    with monkeypatch.context() as patch:
        patch.setattr(tool, "same_as_1316", refuse)
        with pytest.raises(tool.StackError, match="1316"):
            tool.run(tmp_path / "db", made, tmp_path / "a", True)
    with monkeypatch.context() as patch:
        patch.setattr(tool, "run_used", used)
        patch.setattr(tool, "same_h2", lambda *a: ["trades.csv: 1 rows differ"])
        with pytest.raises(tool.StackError, match="864"):
            tool.run(tmp_path / "db", made, tmp_path / "b", True)
    for name in ("a", "b"):
        assert [p for p in (tmp_path / name).rglob("*") if p.is_file()] == []


def test_the_inventory_run_writes_no_result(made, tmp_path):
    tool.run(tmp_path / "db", made, tmp_path / "a", False)
    names = {p.name for p in (tmp_path / "a").iterdir()}
    assert names == {"used", "inventory.json", "inventory.md", "timings.json"}


def test_the_definitions_are_frozen():
    assert tool.definitions_sha256() == DEFINITIONS_SHA256
