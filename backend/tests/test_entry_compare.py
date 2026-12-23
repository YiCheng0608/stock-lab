"""entry_compare (#1842): one list, three entries, one sale session, on
in-memory panels and #1604's fixture (test_backtest_baseline.copy_db)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import random
import sys
from collections import Counter
from pathlib import Path

import pytest

_BASE = Path(__file__).resolve().parent / "test_backtest_baseline.py"
_spec = importlib.util.spec_from_file_location("_entry_compare_base", _BASE)
base = importlib.util.module_from_spec(_spec)
sys.modules["_entry_compare_base"] = base
_spec.loader.exec_module(base)
copy_db = base.copy_db
_tool, series, market_of = base._tool, base.series, base.market_of

lib = _tool("evidence_lib")
portfolio = _tool("portfolio_research")
bb = _tool("backtest_baseline")
hg = _tool("hold_grid")
tr = _tool("trade_research")
tool = _tool("entry_compare")

DEFINITIONS_SHA256 = "fdd6db257c96239cb7f7635e7cd81b04006b89a5346207d4ee870c42884d39fc"
BUY = 1.0005 * 1.001425
SELL = 0.9995 * (1 - 0.001425 - 0.003)
T = 14  # the signal session: 15 bars, closes 100, high − low 4 (ATR14 = 4)


def after(*bars, suspended=()):
    """A stock flat at 100 (102／98) to T, then ``bars`` (open, high, low, close)."""

    rows = [(100.0, 102.0, 98.0, 100.0)] * (T + 1) + [
        tuple(map(float, b)) for b in bars
    ]
    opens, highs, lows, closes = (list(column) for column in zip(*rows))
    item = series(1, closes, opens=opens, highs=highs, lows=lows)
    for k in suspended:
        for at in range(T + k + 1, len(item.suspended)):
            item.suspended[at] += 1
    return item


def fill(item, method="zone"):
    market = market_of([item])
    ctx = tr.Context(market, Path(), market.panel.sessions[-1])
    last = len(market.panel.sessions) - 1
    return tool.limit_fill(ctx, item, T, last, tool.LIMITS[method])


HIGH = (103, 105, 102, 104)  # a day that never comes back to 100


# --- the limit: from the bars to T, for three sessions ------------------------------------


def test_the_limit_reads_the_bars_to_t_only():
    quiet = after(HIGH, HIGH, HIGH)
    wild = after((50, 200, 10, 150), (1, 300, 1, 2), (9, 9, 9, 9))
    day = quiet.dates[T]
    for depth, expected in ((0.0, 100.0), (1.0, 96.0)):
        assert tool.limit_price(quiet, day, depth) == pytest.approx(expected)
        assert tool.limit_price(wild, day, depth) == tool.limit_price(quiet, day, depth)


def test_the_order_ends_after_the_third_session():
    # The low comes on T+4: not bought, whatever happens after the deadline.
    assert fill(after(HIGH, HIGH, HIGH, (99, 101, 90, 95))).reason == "not_reached"
    third = fill(after(HIGH, HIGH, (103, 104, 99, 101), HIGH))
    assert (third.session, third.price) == (T + 3, pytest.approx(100.0))


def test_a_gap_down_fills_at_the_open():
    got = fill(after((95, 97, 94, 96), HIGH, HIGH))
    assert (got.session, got.price) == (T + 1, pytest.approx(95.0))
    assert got.below and not got.touched  # under the zone's lower edge, 96


def test_a_low_through_the_limit_fills_at_the_limit():
    item = after((103, 104, 97, 101), (101, 102, 95, 99), HIGH)
    got = fill(item)
    assert (got.session, got.price) == (T + 1, pytest.approx(100.0))
    assert not got.below and not got.touched
    deeper = fill(item, "pullback")  # 97 is above 96: the next session's 95
    assert (deeper.session, deeper.price) == (T + 2, pytest.approx(96.0))


def test_a_low_on_the_limit_is_a_fill_and_marked():
    got = fill(after((103, 104, 100, 101), HIGH, HIGH))
    assert got.session == T + 1 and got.touched


def test_a_limit_never_reached_is_missed():
    got = fill(after(HIGH, HIGH, HIGH))
    assert (got.session, got.price, got.reason) == (None, None, "not_reached")


def test_a_session_locked_at_limit_up_does_not_fill():
    up = (110, 110, 110, 110)
    locked = fill(after(up, (121, 121, 121, 121), (133, 133, 133, 133)))
    assert locked.reason == "limit_up"
    # Suspended at 90, then locked at 99, under the limit of 100: still no fill.
    under = after((90, 90, 90, 90), (99, 99, 99, 99), HIGH, suspended=(1,))
    assert fill(under).reason == "limit_up"
    free = after((90, 90, 90, 90), (99, 99, 98, 99), HIGH, suspended=(1,))
    assert (fill(free).session, fill(free).price) == (T + 2, pytest.approx(99.0))


def test_a_suspended_session_does_not_fill_and_still_counts():
    day = (99, 101, 98, 100)
    assert fill(after(day, HIGH, HIGH, day, suspended=(1,))).reason == "not_reached"
    assert fill(after(day, day, day, suspended=(1, 2, 3))).reason == "not_tradable"
    assert fill(after(day, day, HIGH, suspended=(1,))).session == T + 2


def test_no_close_or_no_atr_is_no_order():
    item = after(HIGH, HIGH, HIGH)
    item.high[T - 3] = 0.0
    assert fill(item).reason == "not_reached"  # T's close needs no ATR14
    assert fill(item, "pullback").reason == "no_limit"
    item.close[T] = float("nan")
    assert fill(item).reason == "no_limit"


# --- the engine with replaced quotes ----------------------------------------------------------


def random_market(seed=7, stocks=9, sessions=70):
    """Walks with days at both limits, suspensions and stocks that stop."""

    rng = random.Random(seed)
    items = []
    for name in range(1, stocks + 1):
        rows, close = [], 100.0
        for _ in range(sessions if name % 4 else sessions - 20):
            step = rng.choice([-0.1, 0.1, *[rng.uniform(-0.05, 0.05)] * 6])
            new = round(close * (1 + step), 2)
            if abs(step) == 0.1:
                rows.append((new, new, new, new))
            else:
                opened = round(close * (1 + rng.uniform(-0.03, 0.03)), 2)
                rows.append((opened, max(opened, new) + 1, min(opened, new) - 1, new))
            close = new
        opens, highs, lows, closes = (list(c) for c in zip(*rows))
        item = series(name, closes, opens=opens, highs=highs, lows=lows)
        for at in range(len(item.dates)):
            if rng.random() < 0.05:
                for later in range(at + 1, len(item.suspended)):
                    item.suspended[later] += 1
        items.append(item)
    market = market_of(items)
    ended = bb.last_bars(market.panel, {k: "delisted" for k in range(4, 99, 4)})
    return market, ended, rng


def random_names(rng, first, last, stocks=9):
    return {s: rng.sample(range(1, stocks + 1), 6) for s in range(first, last)}


@pytest.mark.parametrize("hold", [5, 20])
def test_the_open_through_the_replaced_quotes_is_the_engine_itself(hold):
    market, ended, rng = random_market()
    last = len(market.panel.sessions) - 1
    names = random_names(rng, T, last - hold + 1)
    quote = bb.exit_quote(market, ended)
    picks = bb.tradable_picks({s + 1: n for s, n in names.items()}, ended, Counter())
    direct = portfolio.simulate(picks, quote, T + 1, last, hold, tool.TOP)
    assert direct.counts["limit_up"] and direct.counts["not_tradable"]
    due = {s - 1: n[: tool.TOP] for s, n in picks.items()}
    plan = {(s, n): tool.open_fill(quote, n, s) for s in due for n in due[s]}
    mine = tool.trade(due, plan, quote, T + 1, last, hold)
    assert mine.returns == portfolio.daily_returns(direct.equity)  # bit for bit
    assert mine.invested == direct.invested
    assert mine.positions == direct.positions


def test_a_later_fill_waits_in_cash_and_sells_on_the_baseline_s_session():
    # Bought T+3 at 100, sold T+5 (K=5) at 110; the baseline bought at 103.
    item = after(HIGH, HIGH, (103, 104, 99, 101), HIGH, (108, 111, 107, 110))
    market = market_of([item])
    quote = bb.exit_quote(market, {})
    key = (T, 1)
    plan = {key: fill(item)}
    got = tool.trade({T: [1]}, plan, quote, T + 1, T + 5, 5)
    assert got.returns[:2] == pytest.approx([0.0, 0.0], abs=1e-12)
    assert got.invested[:2] == pytest.approx([0.0, 0.0], abs=1e-12)
    assert got.invested[2] == pytest.approx(1 / 25, rel=0.02)
    (p,) = got.positions
    assert (p.instrument_id, p.bought, p.sold, p.how) == (1, T + 3, T + 5, "close")
    assert got.net[key] == pytest.approx(110 * SELL / (100 * BUY) - 1)
    missed = tool.trade({T: [1]}, {key: tool.Fill(None, None, "not_reached")}, quote, T + 1, T + 5, 5)  # fmt: skip
    assert missed.returns == [0.0] * 5 and missed.positions == [] and missed.net == {}


def test_a_fill_may_never_fall_on_the_sale_s_session():
    with pytest.raises(tool.EntryError):
        tool.trade({}, {}, None, 0, 5, tool.WAIT)


# --- the two columns ------------------------------------------------------------------------------


def test_each_name_is_bought_or_missed_and_the_columns_add_up():
    filled, no = tool.Fill(1, 9.0, "filled"), tool.Fill(None, None, "not_reached")
    plan = {(0, 1): filled, (0, 2): no, (0, 3): no, (0, 4): filled, (0, 5): no}
    mine = {(0, 1): 0.05, (0, 4): -0.02}
    other = {(0, 1): 0.03, (0, 2): 0.10, (0, 3): -0.04, (0, 5): None}
    got = tool.split_by_name(plan, mine, other)
    assert (got["names"], got["unsold"], got["missed_names"]) == (4, 1, 2)
    assert got["bought"] == pytest.approx((0.02 - 0.02) / 4)
    assert got["missed"] == pytest.approx((-0.10 + 0.04) / 4)
    assert got["difference"] == pytest.approx(got["bought"] + got["missed"])
    assert got["missed_at_baseline"] == {
        "count": 2, "mean": pytest.approx(0.03), "win_rate": 0.5,
    }  # fmt: skip
    assert got["bought_only_by_limit"]["count"] == 1


def test_the_contrast_curve_buys_the_missed_names_as_the_baseline():
    filled, no = tool.Fill(3, 9.0, "filled"), tool.Fill(None, None, "not_reached")
    opened = tool.Fill(1, 10.0, "filled")
    got = tool.contrast({(0, 1): filled, (0, 2): no}, {(0, 1): opened, (0, 2): opened})
    assert got == {(0, 1): filled, (0, 2): opened}


def test_the_windows_columns_add_up_on_the_means():
    market, ended, rng = random_market(sessions=200)
    dates = market.panel.sessions[:185]
    curves = {
        name: [rng.uniform(-0.02, 0.02) for _ in dates]
        for name in ("mine", "contrast", "base")
    }
    got = tool.paired(curves, dates)
    assert got["60"]["windows"] == 3 and got["60"]["thin"]
    for width in ("60", "120"):
        w = got[width]
        assert w["mean"] == pytest.approx(w["mean_bought"] + w["mean_missed"])
    same = tool.paired({**curves, "mine": curves["base"]}, dates)["60"]
    assert same["median"] == same["mean"] == same["wins"] == 0
    assert tool.paired(curves, dates[:30])["60"] == {"windows": 0, "thin": True}


def test_the_expectancy_without_the_touches_only_above_five_percent():
    def traded(count):
        positions = [
            portfolio.Position(0, k, 1.0, 1, 5, 1.0, 1.0, 5, 1.1 if k else 0.8, "close")
            for k in range(count)
        ]
        net = {(0, p.instrument_id): bb.trade_return(p) for p in positions}
        plan = {key: tool.Fill(1, 1.0, "filled", touched=key[1] == 0) for key in net}
        return tool.touches(plan, tool.Traded([], [], positions, net))

    few = traded(20)  # exactly 5%
    assert (few["count"], few["expectancy_without"]) == (1, None)
    assert few["mean"] == pytest.approx(-0.2)
    assert traded(10)["expectancy_without"] == pytest.approx(0.1)


# --- the command on #1604's fixture ------------------------------------------------------------------


@pytest.fixture
def allowed(copy_db, tmp_path, monkeypatch):
    research = lib._load("backtest_research")
    monkeypatch.setattr(research, "daily_window_problem", lambda now: None)
    monkeypatch.setenv("STOCK_DATA_DIR", str(tmp_path / "production"))
    return ["--db", str(copy_db), "--min-free-gb", "0",
            "--first", base.trading_days(base.SESSIONS)[240].isoformat()]  # fmt: skip


def command(module, args):
    """``main`` as its own process: loading a market points STOCK_DATA_DIR at
    the database's folder, which the next ``main`` would refuse."""

    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("STOCK_DATA_DIR", "/nowhere")
        return module.main(args)


def evidence_of(tmp_path, args):
    folder = tmp_path / "1697"
    assert command(hg, [*args, "--out", str(folder / "run")]) == 0
    names = ("grid.csv", "rolling.csv", "tables.json")
    sums = [
        f"{hashlib.sha256((folder / 'run' / n).read_bytes()).hexdigest()}  run/{n}"
        for n in names
    ]
    (folder / "SHA256SUMS").write_text("\n".join(sums) + "\n", encoding="utf-8")
    return folder


def test_each_cell_is_its_own_file_and_the_baseline_is_the_grid_s(
    allowed, tmp_path, copy_db
):
    before = hashlib.sha256(copy_db.read_bytes()).hexdigest()
    evidence = evidence_of(tmp_path, allowed)
    args = [*allowed, "--evidence", str(evidence), "--segment", "used"]
    first, second = tmp_path / "a", tmp_path / "b"
    assert command(tool, [*args, "--out", str(first), "--pool", "short_pool"]) == 0
    assert [p.name for p in (first / "cells").iterdir()] == ["used-short_pool.json"]
    short = first / "cells" / "used-short_pool.json"
    stamp = short.stat().st_mtime_ns
    assert command(tool, [*args, "--out", str(first)]) == 0  # only the other pool runs
    assert short.stat().st_mtime_ns == stamp
    assert command(tool, [*args, "--out", str(second)]) == 0
    for name in ("cells/used-short_pool.json", "cells/used-candidate_pool.json",
                 "lists/used.json", "lists/explore.json"):  # fmt: skip
        assert (first / name).read_bytes() == (second / name).read_bytes(), name
    for path in (first / "cells").iterdir():
        cell = json.loads(path.read_text(encoding="utf-8"))
        assert cell["baseline_check"] == "same"
        assert list(cell["methods"]) == ["open", "zone", "pullback"]
        for m in cell["methods"].values():
            assert m["due"] == m["bought"] + sum(m["missed"].values())
            assert m["bought"] == sum(m["filled_on"].values())
    assert not (first / "summary.md").exists()  # two of the four cells
    assert hashlib.sha256(copy_db.read_bytes()).hexdigest() == before


def test_a_baseline_unlike_1697_stops_the_cell(allowed, tmp_path):
    evidence = evidence_of(tmp_path, allowed)
    path = evidence / "run" / "tables.json"
    tables = json.loads(path.read_text(encoding="utf-8"))
    cell = tables["segments"]["used"]["pools"]["short_pool"]["5"]
    cell["top5"]["all"]["return"] += 1e-12
    old = hashlib.sha256(path.read_bytes()).hexdigest()
    path.write_text(json.dumps(tables), encoding="utf-8")
    sums = evidence / "SHA256SUMS"
    new = hashlib.sha256(path.read_bytes()).hexdigest()
    sums.write_text(sums.read_text().replace(old, new), encoding="utf-8")
    out = tmp_path / "out"
    code = command(
        tool,
        [*allowed, "--evidence", str(evidence), "--out", str(out), "--segment", "used"],
    )
    assert code == 3
    (written,) = (out / "cells").iterdir()
    stored = json.loads(written.read_text(encoding="utf-8"))
    assert stored["baseline_check"] == "different" and "methods" not in stored
    assert stored["baseline_differences"][0].startswith("/top5/all/return")


def test_the_report_labels_the_contrast_and_draws_no_verdict(allowed, tmp_path):
    out = tmp_path / "out"
    assert command(tool, [*allowed, "--out", str(out), "--segment", "used"]) == 0
    cells = [
        json.loads(p.read_text("utf-8")) for p in sorted((out / "cells").iterdir())
    ]
    text = tool.markdown(cells, cells[0]["source"])
    assert f"**{tool.LABEL}。**" in text and tool.CONTRAST in text
    assert tool.hp.THIN in text
    for word in ("比較好", "通過", "勝出"):
        assert word not in text
    tool.write_csv(out / "entries.csv", cells)
    assert len((out / "entries.csv").read_text("utf-8").splitlines()) == 1 + 2 * 3


def test_the_command_refuses_production_and_has_no_validation(
    copy_db, tmp_path, monkeypatch, capsys
):
    research = lib._load("backtest_research")
    monkeypatch.setattr(research, "daily_window_problem", lambda now: None)
    monkeypatch.setenv("STOCK_DATA_DIR", str(copy_db.parent))
    out = str(tmp_path / "o")
    assert tool.main(["--db", str(copy_db), "--out", out, "--min-free-gb", "0"]) == 2
    assert "refused" in json.loads(capsys.readouterr().out)
    with pytest.raises(SystemExit):
        tool._parser().parse_args(
            ["--db", "x", "--out", out, "--segment", "validation"]
        )


def test_the_definitions_are_pinned():
    assert (tool.HOLDS, tool.WAIT, tool.LIMITS) == (
        {"short_pool": 5, "candidate_pool": 20}, 3, {"zone": 0.0, "pullback": 1.0},
    )  # fmt: skip
    assert tool.WAIT == tr.HYPOTHESES["S1"]["entry_days"]
    assert tool.LIMITS["pullback"] == tr.HYPOTHESES["S1"]["zone_atr"]
    assert tool.definitions_sha256() == DEFINITIONS_SHA256
