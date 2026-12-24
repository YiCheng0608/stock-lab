"""momentum_baseline (#1875): the list, one momentum, the pool and TAIEX on the
same dates, money and costs, on in-memory panels and #1604's fixture."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import random
import shutil
import sqlite3
import sys
from datetime import timedelta
from pathlib import Path

import pytest

_BASE = Path(__file__).resolve().parent / "test_backtest_baseline.py"
_spec = importlib.util.spec_from_file_location("_momentum_base", _BASE)
base = importlib.util.module_from_spec(_spec)
sys.modules["_momentum_base"] = base
_spec.loader.exec_module(base)
copy_db = base.copy_db
_tool, series, market_of = base._tool, base.series, base.market_of

lib = _tool("evidence_lib")
pr = _tool("portfolio_research")
bb = _tool("backtest_baseline")
hg = _tool("hold_grid")
ec = _tool("entry_compare")
tool = _tool("momentum_baseline")

DEFINITIONS_SHA256 = "8597485c37199d1be478da7c28ad9ff4ae446e51eef567d29ac951efc98d284e"
T = 245
DAY = base.DAY0


def stock(name, far=100.0, near=100.0, n=T + 30, volume=6_000_000.0, seed=None):
    """Flat at 100 but for the two closes the momentum of T reads."""

    closes = [100.0] * n
    closes[T - 240], closes[T - 20] = far, near
    return series(name, closes, volumes=[volume] * n)


def suspend(item, at):
    for later in range(at + 1, len(item.suspended)):
        item.suspended[later] += 1


def ranked(items, at=T):
    panel = market_of(items).panel
    days = list(panel.sessions)
    panel.index_close.update({day: 1000.0 for day in days})
    return tool.momentum_day(panel, days, at)


# --- the momentum list ---------------------------------------------------------------


def test_the_highest_first_and_each_pool_its_own_floor():
    items = [
        stock(1, near=110),
        stock(2, near=130),
        stock(3, near=150, volume=2_000_000.0),  # 2,000 lots: not the short pool's
        stock(4, near=190, volume=900_000.0),  # 900 lots: in neither
    ]
    names, counts = ranked(items)
    assert names == {"short_pool": [2, 1], "candidate_pool": [3, 2, 1]}
    assert counts["short_pool"]["universe"] == 2
    assert counts["candidate_pool"]["ranked"] == 3


def test_nothing_after_t_moves_t_s_list():
    rng = random.Random(3)
    items = [stock(n, near=100 + n) for n in range(1, 9)]
    # Just under the short pool's floor: T+1's volume would put it in.
    items.append(stock(9, near=300, volume=4_900_000.0))
    before, counted = ranked(items)
    assert 9 not in before["short_pool"] and before["candidate_pool"][0] == 9
    for item in items:
        for at in range(T + 1, len(item.dates)):
            item.close[at] = item.open[at] = rng.uniform(1, 500)
            item.volume[at] = 9e9 if at == T + 1 else rng.choice([0.0, 9e9])
        suspend(item, T + 1)
    assert ranked(items) == (before, counted)
    items[0].close[T - 20] = 400.0  # a bar it does read
    assert ranked(items)[0] != before


def test_a_tie_is_broken_by_the_neutral_hash():
    names, _ = ranked([stock(n, near=120) for n in (5, 3, 8, 1)])
    day = DAY + timedelta(days=T)
    expected = sorted((1, 3, 5, 8), key=lambda n: pr.tie_break(day, n))
    assert names["short_pool"] == expected


def test_the_suspended_the_short_and_the_missing_are_counted_not_ranked():
    halted, far, near, gone = (stock(n, near=150) for n in (1, 2, 3, 4))
    suspend(halted, T)
    suspend(far, T - 240)
    near.close[T - 20] = float("nan")
    gone.close[T] = float("nan")
    names, counts = ranked([halted, far, near, gone, stock(5)])
    assert names["short_pool"] == [5]
    assert counts["short_pool"] == {
        "universe": 5, "ranked": 1, "suspended_or_no_close": 2,
        "short_history": 0, "far_or_near_missing": 2,
    }  # fmt: skip
    # The 241st bar is the first ranked: index 240, not 239.
    flat = [series(1, [100.0] * 300, volumes=[6e6] * 300)]
    assert ranked(flat, 239)[1]["short_pool"]["short_history"] == 1
    assert ranked(flat, 240)[0]["short_pool"] == [1]


# --- the same money, trades and costs --------------------------------------------------


def walk(seed=7, stocks=9, sessions=70):
    rng = random.Random(seed)
    items = []
    for name in range(1, stocks + 1):
        closes, opens = [100.0], [100.0]
        for _ in range(sessions - 1):
            step = rng.choice([-0.1, 0.1, *[rng.uniform(-0.04, 0.04)] * 6])
            opens.append(closes[-1] * (1 + step))
            closes.append(opens[-1])
        items.append(series(name, closes, opens=opens))
    return market_of(items), rng


def traded(market, picks, hold=5, top=5):
    last = len(market.panel.sessions) - 1
    return tool.trade(picks, bb.exit_quote(market, {}), 1, last, hold, top)


def test_costs_are_the_only_difference_and_are_put_back():
    market, rng = walk()
    picks = {s: rng.sample(range(1, 10), 6) for s in range(1, 65)}
    constants = pr.SLIPPAGE, pr.FEE, pr.TAX
    first = traded(market, picks)
    assert first.counts["limit_up"]  # the walk does lock
    assert (pr.SLIPPAGE, pr.FEE, pr.TAX) == constants
    second = traded(market, picks)  # after a run before costs
    assert second.returns == first.returns and second.trades == first.trades
    direct = pr.simulate(
        picks, bb.exit_quote(market, {}), 1, len(market.panel.sessions) - 1, 5, 5
    )
    assert first.returns["net"] == pr.daily_returns(direct.equity)
    for net, gross in zip(first.trades["net"], first.trades["gross"]):
        assert (1 + net) / (1 + gross) == pytest.approx(tool.cost_factor())
    assert tool.cost_factor() == pytest.approx(
        0.9995 * (1 - 0.001425 - 0.003) / (1.0005 * 1.001425)
    )
    with pytest.raises(RuntimeError):
        with tool.costless():
            assert pr.FEE == 0.0
            raise RuntimeError
    assert (pr.SLIPPAGE, pr.FEE, pr.TAX) == constants


def test_a_trade_across_a_window_s_edge_is_left_out_and_counted():
    def held(bought, sold):
        how = None if sold is None else "close"
        proceeds = None if sold is None else 1.1
        due = bought + 4
        return pr.Position(0, 1, 1.0, bought, due, 1.0, 1.0, sold, proceeds, how)

    # 130 sessions: the main 60-session windows are rows 0..59 and 60..119.
    positions = [held(10, 14), held(58, 62), held(70, 74), held(125, 129)]
    positions.append(held(118, None))
    dates = [DAY + timedelta(days=k) for k in range(130)]
    returns = [None if p.sold is None else 0.1 for p in positions]
    mine = tool.Traded({}, {"net": returns, "gross": returns}, [], [], positions)
    got = tool.window_trades(mine, dates, 0)
    assert (got["60"]["trades"], got["60"]["crossing"], got["60"]["outside"]) == (
        2, 2, 1,
    )  # fmt: skip
    assert (got["120"]["trades"], got["120"]["crossing"]) == (3, 1)


def test_the_windows_are_paired_and_do_not_overlap():
    dates = [DAY + timedelta(days=k) for k in range(130)]
    got = tool.paired([0.01] + [0.0] * 129, [0.0] * 130, dates)
    assert got["60"]["windows"] == 2 and got["60"]["thin"]
    assert got["60"]["wins"] == 1 and got["60"]["median"] == pytest.approx(0.005)
    assert tool.paired([0.0] * 9, [0.0] * 9, dates[:9])["60"]["windows"] == 0


def test_the_renewal_reads_the_evening_before_the_sale():
    p = pr.Position(0, 7, 1.0, 11, 15, 1.0, 1.0)  # T = 10, K = 5: due on 15
    only_before, only_after = {14: [7], 15: []}, {14: [], 15: [7]}
    got = tool.renewal([p], only_before)
    assert got["share"] == 1.0 and got["saving_cap"] == pytest.approx(0.00685)
    assert tool.renewal([p], only_after)["share"] == 0.0
    assert tool.renewal([p], {})["no_list"] == 1


# --- the rules fixed before the numbers ---------------------------------------------------


def cells_with(sign=1.0, wins=12, renewal=0.3, **changed):
    out = {}
    for segment in tool.SEGMENTS:
        for hold in tool.HOLDS:
            windows = {
                width: {
                    "windows": 20, "wins": wins, "median": sign, "median_low": sign,
                    "median_high": sign,
                }
                for width in ("60", "120")
            }  # fmt: skip
            out[segment, hold] = {
                "paired": {tool.MAIN_PAIR: {"net": windows}},
                "methods": {"list": {"renewal": {"share": renewal}}},
            }
    for key, value in changed.items():
        segment, hold, width, field = key.split("_", 3)
        out[segment, int(hold)]["paired"][tool.MAIN_PAIR]["net"][width][field] = value
    return out


def test_the_verdict_needs_every_condition():
    def result(**kwargs):
        got = tool.verdict(cells_with(**kwargs), "short_pool")
        return got["result"], got["item_132"]

    assert result() == ("better", "against_list")
    assert result(wins=11) == ("unclear", "against_list_and_momentum")
    for key in (
        "explore_5_60_median", "explore_5_60_median_low", "explore_5_120_median",
        "used_5_60_median", "explore_10_60_median", "explore_20_60_median",
    ):  # fmt: skip
        assert result(**{key: 0.0})[0] == "unclear", key
    assert result(sign=-1.0, wins=8)[0] == "worse"
    assert result(sign=-1.0, wins=9)[0] == "unclear"
    assert result(renewal=0.199)[1] == "skip"
    assert result(renewal=0.2)[1] == "against_list"
    # The candidate pool is judged at K=20.
    assert tool.verdict(cells_with(), "candidate_pool")["hold"] == 20


# --- the command on #1604's fixture ----------------------------------------------------------


@pytest.fixture
def allowed(copy_db, tmp_path, monkeypatch):
    research = lib._load("backtest_research")
    monkeypatch.setattr(research, "daily_window_problem", lambda now: None)
    return ["--db", str(copy_db), "--min-free-gb", "0",
            "--first", base.trading_days(base.SESSIONS)[240].isoformat()]  # fmt: skip


def command(module, args):
    """``main`` with STOCK_DATA_DIR elsewhere: loading a market points it at
    the database's folder, which the next ``main`` would refuse."""

    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("STOCK_DATA_DIR", "/nowhere")
        return module.main(args)


def sums(folder, names):
    lines = [
        f"{hashlib.sha256((folder / n).read_bytes()).hexdigest()}  {n}" for n in names
    ]
    (folder / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8")


@pytest.fixture
def inputs(allowed, tmp_path):
    grid, lists = tmp_path / "1697", tmp_path / "1842"
    assert command(hg, [*allowed, "--out", str(grid / "run")]) == 0
    sums(grid, tool.hp.INPUTS)
    args = [*allowed, "--out", str(lists / "run1"), "--segment", "used"]
    assert command(ec, [*args, "--pool", "short_pool"]) == 0
    sums(lists, [f"{tool.LISTS}/{s}.json" for s in tool.SEGMENTS])
    return [*allowed, "--lists", str(lists), "--evidence", str(grid),
            "--segment", "used"]  # fmt: skip


def test_the_four_share_dates_money_and_costs(inputs, tmp_path, copy_db, monkeypatch):
    before = hashlib.sha256(copy_db.read_bytes()).hexdigest()
    asked, real = [], tool.trade

    def recorded(picks, quote, first, last, hold, top):
        result = real(picks, quote, first, last, hold, top)
        asked.append((first, last, hold, top, result))
        return result

    monkeypatch.setattr(tool, "trade", recorded)
    first, second = tmp_path / "a", tmp_path / "b"
    holds = ["--hold", "5", "--hold", "10"]
    assert command(tool, [*inputs, *holds, "--out", str(first)]) == 0
    kept = first / "cells" / "used-short_pool-K5.json"
    stamp = kept.stat().st_mtime_ns
    assert command(tool, [*inputs, *holds, "--out", str(first)]) == 0
    assert kept.stat().st_mtime_ns == stamp
    assert command(tool, [*inputs, *holds, "--out", str(second)]) == 0
    paths = sorted(p.relative_to(first) for p in first.glob("*/*.json"))
    assert len(paths) == 5  # the momentum list and four cells
    for name in paths:
        assert (first / name).read_bytes() == (second / name).read_bytes(), name
    cells = [json.loads(p.read_text("utf-8")) for p in (first / "cells").iterdir()]
    # Per cell the list, the momentum and the pool: the same sessions, accounts
    # and curve length; five shares of an account each, the pool all its names.
    assert len(asked) == 2 * len(cells) * len(tool.TRADED)
    spans = {(c["first_session"], c["last_session"], c["hold"]) for c in cells}
    days = [day.isoformat() for day in base.trading_days(base.SESSIONS)]
    traded_spans = set()
    for at in range(0, len(asked), len(tool.TRADED)):
        three = asked[at : at + len(tool.TRADED)]
        assert len({call[:3] for call in three}) == 1
        assert [call[3] for call in three] == [5, 5, None]
        start, end, hold = three[0][:3]
        for *_, result in three:
            assert len(result.returns["net"]) == end - start + 1
            assert len(result.returns["gross"]) == end - start + 1
        traded_spans.add((end - start + 1, hold))
    assert traded_spans == {
        (days.index(end) - days.index(start) + 1, hold) for start, end, hold in spans
    }
    for cell in cells:
        assert cell["baseline_check"] == "same"
        dates = {m["samples"]["matured"] for m in cell["methods"].values()}
        assert dates == {cell["list_dates"]}
        past = cell["methods"]["momentum"]["samples"]["immature"]
        assert past == cell["list_dates_past_the_segment"] == cell["hold"] - 1
        for m in cell["methods"].values():
            f = m["fills"]
            missed = f["limit_up"] + f["not_tradable"] + f["gone_before_buy"]
            assert f["due"] == f["bought"] + missed
            if m["every"]["trades"]:
                assert m["every"]["expectancy_gross"] > m["every"]["expectancy"]
            assert m["net"]["daily_stdev"] is not None
        assert cell["methods"]["momentum"]["fills"]["bought"] > 0
        assert cell["taiex"]["note"] == tool.REFERENCE
    assert not (first / "summary.md").exists()  # not every cell
    assert hashlib.sha256(copy_db.read_bytes()).hexdigest() == before
    stored = json.loads((first / "momentum" / "used.json").read_text("utf-8"))
    coverage = {"used": stored["coverage"]}
    text = tool.markdown(cells, coverage, cells[0]["source"], [])
    assert f"**{tool.LABEL}。**" in text and tool.REFERENCE in text
    for note in tool.NOTES:
        assert note in text
    assert "每日報酬標準差" in text and "最多省下" in text
    tool.write_csv(first / "paired.csv", cells)
    lines = (first / "paired.csv").read_text("utf-8").splitlines()
    assert len(lines) == 1 + len(cells) * len(tool.PAIRS) * 2 * 2


def test_a_wal_database_without_side_files_is_read_on_a_read_only_mount(
    copy_db, tmp_path
):
    folder = tmp_path / "volume"
    folder.mkdir()
    db = folder / "stock.db"
    shutil.copy(copy_db, db)
    con = sqlite3.connect(db)
    con.execute("pragma journal_mode=wal")
    con.close()  # the last connection takes the -wal and -shm along
    report = lib.research_report()
    own = report.connect_read_only
    folder.chmod(0o555)
    try:
        with pytest.raises(sqlite3.OperationalError):
            pr.copy_facts(db)
        with tool.reading(db):
            assert pr.copy_facts(db)["latest"]
            reader = lib.connect_read_only(db)
            with pytest.raises(sqlite3.OperationalError):
                reader.execute("create table x (y)")
            reader.close()
        assert report.connect_read_only is own
    finally:
        folder.chmod(0o755)


def test_a_database_changed_while_read_is_not_to_be_used(
    tmp_path, copy_db, monkeypatch
):
    db = tmp_path / "stock.db"
    shutil.copy(copy_db, db)
    monkeypatch.setattr(
        tool.read_db, "open_db", lambda path: (sqlite3.connect(path), True)
    )
    with pytest.raises(tool.MomentumError):
        with tool.reading(db):
            lib.connect_read_only(db).close()
            with db.open("ab") as handle:
                handle.write(b"x")


def test_a_baseline_unlike_1697_stops_the_run(inputs, tmp_path):
    grid = tmp_path / "1697"
    path = grid / "run" / "tables.json"
    tables = json.loads(path.read_text("utf-8"))
    cell = tables["segments"]["used"]["pools"]["short_pool"]["5"]
    cell["pool"]["all"]["return"] += 1e-12
    path.write_text(json.dumps(tables), encoding="utf-8")
    sums(grid, tool.hp.INPUTS)
    out = tmp_path / "out"
    assert command(tool, [*inputs, "--out", str(out)]) == 3
    (written,) = (out / "cells").iterdir()
    stored = json.loads(written.read_text("utf-8"))
    assert stored["baseline_check"] == "different" and "methods" not in stored


def test_changed_lists_and_the_validation_segment_are_refused(tmp_path, copy_db):
    lists = tmp_path / "1842"
    for segment in tool.SEGMENTS:
        path = lists / tool.LISTS / f"{segment}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"days": []}', encoding="utf-8")
    sums(lists, [f"{tool.LISTS}/{s}.json" for s in tool.SEGMENTS])
    tool.verify_lists(lists)
    path.write_text('{"days": [1]}', encoding="utf-8")
    with pytest.raises(tool.MomentumError):
        tool.verify_lists(lists)
    with pytest.raises(tool.MomentumError):
        tool.days_of([["2022-01-03", [1], [1]]], "explore")
    with pytest.raises(tool.MomentumError):
        tool.run(copy_db, lists / "out", lists, None)
    with pytest.raises(SystemExit):
        tool._parser().parse_args(
            ["--db", "x", "--out", "y", "--lists", "z", "--segment", "validation"]
        )


def test_the_command_refuses_production(copy_db, monkeypatch, capsys):
    monkeypatch.setenv("STOCK_DATA_DIR", str(copy_db.parent))
    args = ["--db", str(copy_db), "--out", "x", "--lists", "y", "--min-free-gb", "0"]
    assert tool.main(args) == 2
    assert "refused" in json.loads(capsys.readouterr().out)


def test_the_definitions_are_pinned():
    assert (tool.r10.MOM_FAR, tool.r10.MOM_NEAR, tool.TOP) == (240, 20, 5)
    assert tool.floors() == (20, {"short_pool": 5000.0, "candidate_pool": 1000.0})
    assert (tool.WIN_SHARE, tool.WORSE_SHARE, tool.RENEWAL_FLOOR) == (0.6, 0.4, 0.2)
    assert tool.definitions_sha256() == DEFINITIONS_SHA256
