"""zone_history (#1993): the common list dates and the 60-date windows, an
empty day in cash, no refill, both ways of counting a trade by hand, the
published cell first, the frozen hashes and nothing after the segment."""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import json
import shutil
import sqlite3
import statistics
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

_BASE = Path(__file__).resolve().parent / "test_momentum_baseline.py"
_spec = importlib.util.spec_from_file_location("_zone_history_base", _BASE)
walks = importlib.util.module_from_spec(_spec)
sys.modules["_zone_history_base"] = walks
_spec.loader.exec_module(walks)
base, bb, pr, lib = walks.base, walks.bb, walks.pr, walks.lib
copy_db, allowed, inputs = walks.copy_db, walks.allowed, walks.inputs
tool = walks._tool("zone_history")
fw, tzp = tool.fw, tool.tzp

DEFINITIONS_SHA256 = "1e7490b7a1b68d52e10040b6499ee06f1bcd1c38507f39199194c9e898667beb"
DAYS = base.trading_days(base.SESSIONS)
COST = (1 - 0.0005) * (1 - 0.001425 - 0.003) / ((1 + 0.0005) * (1 + 0.001425))


# --- hand-made list dates ---------------------------------------------------------------


def listed(panel, at, candidate, short=(), met=()):
    """The list date on session ``at`` with the pools given, by the preview's
    own zones, de-duplication and counts."""

    def picks(names):
        return [bb.Pick(name, rank, ()) for rank, name in enumerate(names, start=1)]

    item = bb.Day(panel.sessions[at], picks(short), picks(candidate), {}, "")
    return tool.list_day(panel, item, set(met))


def flat(stocks=12, sessions=90, price=100.0):
    return base.market_of(
        [base.series(name, [price] * sessions) for name in range(1, stocks + 1)]
    )


def test_the_dates_and_the_limits_are_the_issue_s():
    assert (tool.FIRST, tool.LAST) == (date(2024, 9, 30), date(2026, 11, 13))
    assert tool.WINDOW == 60 and tool.CODES == ("TZT", "TZW")
    assert [fw.zone_sizing(code)["hold"] for code in tool.CODES] == [10, 20]
    assert (tool.OVERLAP_LIMIT, tool.DRAWDOWN_LIMIT) == (0.5, -0.05)
    flags = {a for x in tool._parser()._actions for a in x.option_strings}
    assert flags == {
        "-h", "--help", "--db", "--out", "--evidence", "--inventory", "--jobs",
        "--min-free-gb",
    }  # fmt: skip


def test_a_common_list_date_is_due_by_the_last_session_in_both_zones():
    panel = flat(sessions=40).panel
    end, position = 39, tool.positions_of(panel)
    days = [listed(panel, at, [1, 2] if at != 5 else []) for at in range(39)]
    common = tool.common_days(days, position, end)
    # 19 + 20 = 39 is due on the last session, 20 + 20 one session too late;
    # session 5 has no candidate pool.
    assert position[common[-1].day] == 19
    assert [position[d.day] for d in common] == [a for a in range(20) if a != 5]


def test_the_windows_are_cut_backwards_and_never_overlap(monkeypatch):
    common = list(range(200))
    got = tool.windows_of(common)
    assert [(w[0], w[-1], len(w)) for w in got] == [
        (140, 199, 60), (80, 139, 60), (20, 79, 60),
    ]  # fmt: skip
    assert len(tool.windows_of(common[:60])) == 1
    with pytest.raises(tool.ZoneError, match="59 common"):
        tool.windows_of(common[:59])


def test_the_trend_zone_is_not_refilled_and_an_empty_day_is_cash():
    market = flat()
    panel = market.panel
    # No name meets the trend: its top 5 is the swing zone's, all moved there.
    empty = listed(panel, 1, range(1, 9))
    # 6 and 7 meet it: they lead, 1–3 follow and are the swing zone's.
    two = listed(panel, 2, range(1, 9), met=[6, 7])
    assert empty.names("TZT") == [] and two.names("TZT") == [6, 7]
    assert empty.names("TZW") == two.names("TZW") == [1, 2, 3, 4, 5]
    end = len(panel.sessions) - 1
    got = tool.trade(market, [empty, two], "TZT", {}, market.quote, end)
    assert got.block["list_dates"] == 2
    assert got.block["counts"]["empty_days"] == 1
    assert got.block["counts"]["under_top_days"] == 2
    assert got.block["counts"]["mean_after"] == 1.0
    assert got.block["fills"]["due"] == got.block["fills"]["bought"] == 2
    # The curve starts on the empty day's own buy session, all in cash.
    assert got.dates[0] == panel.sessions[2] and got.dates[-1] == panel.sessions[12]
    assert got.returns["zone"][0] == 0.0 and got.returns["pool"][0] < 0
    # One tenth of the money, two of its five shares, one round trip.
    spent = 0.1 * 2 / 5
    assert got.block["return"] == pytest.approx(spent * (COST - 1))
    # A window of empty days only: no trade, no loss, and no expectancy.
    cash = tool.trade(market, [empty], "TZT", {}, market.quote, end)
    assert set(cash.returns["zone"]) == {0.0}
    assert cash.block["trades"]["all"] == {"trades": 0}


def test_a_name_gone_before_its_buy_is_due_and_missed_not_refilled():
    market = flat()
    day = listed(market.panel, 3, range(1, 9))
    got = tool.trade(market, [day], "TZW", {2: (3, 100.0)}, market.quote, 89)
    fills = got.block["fills"]
    assert (fills["due"], fills["bought"], fills["gone_before_buy"]) == (5, 4, 1)


def test_the_two_ways_of_counting_a_trade_by_hand():
    """Stock 1 bought on sessions 1 and 2: the second buy is of a name held."""

    closes = {1: [100.0] * 90, 2: [100.0] * 90}
    closes[1][20], closes[1][21] = 109.0, 99.0  # the two sales' closes
    closes[2][20] = 95.0
    opens = [100.0] * 90
    items = [base.series(n, c, opens=opens) for n, c in closes.items()]
    market = base.market_of(items)
    days = [listed(market.panel, 0, [1, 2]), listed(market.panel, 1, [1])]
    got = tool.trade(market, days, "TZW", {}, market.quote, 89)
    values = [1.09 * COST - 1, 0.95 * COST - 1, 0.99 * COST - 1]
    trades = got.block["trades"]
    assert trades["duplicates"] == got.block["fills"]["duplicate_holds"] == 1
    assert trades["all"]["trades"] == 3 and trades["first_only"]["trades"] == 2
    assert trades["all"]["expectancy"] == pytest.approx(statistics.fmean(values))
    assert trades["first_only"]["expectancy"] == pytest.approx(
        statistics.fmean(values[:2])
    )
    assert trades["all"]["win_rate"] == pytest.approx(1 / 3)
    assert trades["first_only"]["win_rate"] == 0.5
    assert fw.net_expectancy(got.positions)["mean"] == trades["all"]["expectancy"]


def test_every_window_starts_in_cash_and_stops_when_its_last_buy_is_due():
    market, rng = walks.walk(sessions=80)
    panel, asked = market.panel, []

    def quote(name, s):
        asked.append(s)
        return market.quote(name, s)

    days = [listed(panel, at, rng.sample(range(1, 10), 7)) for at in range(10, 40)]
    got = tool.trade(market, days, "TZW", {}, quote, 59)
    assert (min(asked), max(asked)) == (11, 59)
    assert got.positions[0].cost == pytest.approx(1 / 20 / 5)
    assert got.block["independent"] == 30 // 20
    with pytest.raises(tool.ZoneError, match="not due"):
        tool.trade(market, days, "TZW", {}, market.quote, 58)
    # The engine, the pool and the drawdowns are hold_grid's own baseline.
    whole = bb.baseline(
        market, [d.item for d in days], {}, 59, {}, holds={"candidate_pool": (20,)}
    )["variants"]
    top, pool = (whole[f"candidate_pool:K20:{key}"] for key in ("top5", "pool"))
    assert got.returns["zone"] == top["_returns"]
    assert got.returns["pool"] == pool["_returns"]
    assert got.block["drawdown_gap"] == pytest.approx(
        top["all"]["max_drawdown"] - pool["all"]["max_drawdown"]
    )
    assert got.block["less_pool"] == top["all"]["vs_pool"]


def test_missing_bars_are_counted_from_the_buy_to_the_last_session_held():
    items = [base.series(1, [100.0] * 40), base.series(2, [100.0] * 12)]
    market = base.market_of(items)
    days = [listed(market.panel, 1, [1, 2])]
    got = tool.missing_bars(market, days, lambda d: d.names("TZW"), 20, 39)
    assert (got["picks"], got["picks_touched"]) == (2, 1)
    assert (got["stock_sessions"], got["missing"]) == (40, 10)  # sessions 12–21
    assert [s["symbol"] for s in got["stocks"]] == ["S2"]
    assert len(got["stocks"][0]["no_bar"]) == 10


# --- the table fixed beforehand --------------------------------------------------------------


def block(net=0.01, gap=0.0, overlap=0.4):
    return {
        "trades": {"all": {"trades": 1, "expectancy": net} if net is not None
                   else {"trades": 0}},
        "drawdown_gap": gap,
        "overlaps": {"trend_swing": overlap},
    }  # fmt: skip


def test_the_place_is_the_first_row_that_holds():
    def places(main, whole):
        return [tool.place(code, main, whole)["place"] for code in tool.CODES]

    high = block(overlap=0.51)
    assert places(high, high) == ["merge", "preview"]
    assert places(block(overlap=0.5), high) == ["preview", "preview"]  # one only
    assert places(block(net=0.0), block()) == ["drop", "drop"]
    assert places(block(gap=-0.05), block()) == ["drop", "drop"]  # 5 points exactly
    assert places(block(gap=-0.0499), block()) == ["preview", "preview"]
    assert places(block(net=None), block()) == ["unknown", "unknown"]
    # Only the main window decides; the whole segment is said to agree or not.
    got = tool.place("TZW", block(net=0.01), block(net=-0.01, gap=-0.2))
    assert got["place"] == "preview"
    assert got["whole_agrees"] == {"net": False, "drawdown": False}
    merged = tool.place("TZT", block(-0.01, overlap=0.8), block(overlap=0.8))
    assert (merged["place"], merged["alone"]) == ("merge", "drop")
    states = [
        tool.place("TZT", block(overlap=a), block(overlap=b))["overlap_state"]
        for a, b in ((0.6, 0.6), (0.6, 0.4), (0.4, 0.6), (0.4, 0.4))
    ]
    assert states == ["both", "one", "one", "none"]


def test_the_main_window_s_rank():
    def one(net, gap, excess):
        return {**block(net, gap), "less_pool": {"excess": excess},
                "less_taiex": {"excess": -excess}}  # fmt: skip

    got = tool.ranks([one(0.02, -0.1, 0.0), one(0.03, 0, 0.1), one(0.01, 0, -0.1)])
    assert got == {
        "of": 3, "expectancy": 2, "drawdown_gap": 3, "less_pool": 2, "less_taiex": 2,
    }  # fmt: skip


# --- the command on #1604's fixture ------------------------------------------------------------


@pytest.fixture
def args(inputs, tmp_path, monkeypatch):
    """The fixture's 2 common list dates (sessions 240 and 241), a window each;
    1697 and 1842 as their own tools write them on the same database."""

    db = tmp_path / "db" / "stock.db"
    db.parent.mkdir()
    shutil.copy(inputs[1], db)
    monkeypatch.setattr(tool, "LAST", DAYS[-1])
    monkeypatch.setattr(tool, "WINDOW", 1)
    monkeypatch.setattr(tool, "CHUNK", 5)
    grid = json.loads((tmp_path / "1697/run/tables.json").read_text("utf-8"))
    top = grid["segments"]["used"]["pools"]["candidate_pool"]["20"]["top5"]["all"]
    shown = {
        "win_rate": tool.ec._pct(top["win_rate"], 1),
        "expectancy": tool.ec._pct(top["expectancy"]),
        "max_drawdown": tool.ec._pct(top["max_drawdown"]),
    }
    monkeypatch.setattr(tool, "PUBLISHED", shown)
    return ["--db", str(db), "--min-free-gb", "0", "--evidence", str(tmp_path)]


def go(args, out, *extra):
    return walks.command(tool, [*args, *extra, "--out", str(out)])


def files(out):
    return {
        str(p.relative_to(out)): p.read_bytes()
        for p in sorted(out.rglob("*"))
        if p.is_file() and p.name != "timings.json" and "raw" not in p.parts
    }


def rows_of(path):
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def test_the_run_twice_writes_the_same_bytes(args, tmp_path):
    db = Path(args[1])
    before = hashlib.sha256(db.read_bytes()).hexdigest()
    outs = [tmp_path / "a", tmp_path / "b"]
    # --out may not be inside --evidence: the fixture's folders are named apart.
    args[-1] = str(moved(tmp_path))
    for out, jobs in zip(outs, ("1", "3")):
        assert go(args, out, "--jobs", jobs) == 0
    assert files(outs[0]) == files(outs[1])
    assert set(files(outs[0])) == {
        "summary.md", "tables.json", "picks.csv", "trades.csv", "daily.csv",
    }  # fmt: skip
    assert hashlib.sha256(db.read_bytes()).hexdigest() == before
    tables = json.loads((outs[0] / "tables.json").read_text("utf-8"))
    assert tables["common"] == {
        "list_dates": 2,
        "first_list_date": DAYS[240].isoformat(),
        "last_list_date": DAYS[241].isoformat(),
    }
    assert [w["last_list_date"] for w in tables["windows"]] == [
        DAYS[241].isoformat(), DAYS[240].isoformat(),
    ]  # fmt: skip
    # Every candidate is a swing name on the fixture, so the trend zone is cash.
    trend, swing = (tables["zones"][code] for code in tool.CODES)
    assert trend["whole"]["counts"]["empty_days"] == 2
    assert trend["place"]["place"] == "merge" and trend["place"]["alone"] == "unknown"
    assert swing["whole"]["trades"]["all"]["trades"] > 0
    assert {r["zone"] for r in rows_of(outs[0] / "trades.csv")} == {"TZW"}
    assert go(args, outs[0]) == 3  # not empty


def moved(tmp_path):
    folder = tmp_path / "evidence"
    folder.mkdir()
    for name in ("1842", "1697"):
        (tmp_path / name).rename(folder / name)
    return folder


def test_the_lists_are_forward_watch_s(args, tmp_path):
    """The two zones' rows are ``forward_watch.zone_days``' on the same dates."""

    args[-1] = str(moved(tmp_path))
    assert go(args, tmp_path / "a") == 0
    mine = rows_of(tmp_path / "a" / "picks.csv")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("STOCK_DATA_DIR", "/nowhere")
        market = pr.load_market(
            Path(args[1]), DAYS[0], tmp_path / "raw", capital_reduction=True
        )
        for code in tool.CODES:
            days, _ = fw.zone_days(market, Path(args[1]), [240, 241], code)
            theirs = fw.zone_rows(market.panel, fw.TZ_ZONES[code], days)
            assert [
                {k: v for k, v in row.items() if k != "zone"}
                for row in mine
                if row["zone"] == code
            ] == [{k: str(v) for k, v in row.items()} for row in theirs]


def test_the_inventory_has_no_return(args, tmp_path, monkeypatch):
    args[-1] = str(moved(tmp_path))

    def traded(*_args):
        raise AssertionError("the inventory trades nothing")

    monkeypatch.setattr(fw, "_simulated", traded)
    assert go(args, tmp_path / "a", "--inventory") == 0
    assert set(files(tmp_path / "a")) == {"inventory.json"}
    text = (tmp_path / "a" / "inventory.json").read_text("utf-8")
    assert not any(w in text for w in ("expectancy", "drawdown", "win_rate", "excess"))
    got = json.loads(text)
    assert got["common"]["list_dates"] == 2 and got["left_out"] == 0
    assert got["main"]["missing"]["TZW"]["zone"]["picks"] > 0


def test_nothing_after_the_last_session_is_read(args, tmp_path, monkeypatch):
    """Bars, chips and the index after ``LAST`` change no output but the
    copy's own latest date."""

    args[-1] = str(moved(tmp_path))
    assert go(args, tmp_path / "a") == 0
    con = sqlite3.connect(args[1])
    for table in ("market_bars", "chip_snapshots"):
        fields = [r[1] for r in con.execute(f"pragma table_info({table})")]
        kept = [f for f in fields if f not in ("id", "trading_date")]
        for at in range(1, 4):
            later = (DAYS[-1] + timedelta(days=at)).isoformat()
            values = [
                f"{f} * 3" if f in ("open", "high", "low", "close", "adj_close")
                else f for f in kept
            ]  # fmt: skip
            con.execute(
                f"insert into {table} (trading_date, {', '.join(kept)}) "
                f"select ?, {', '.join(values)} from {table} where trading_date = ?",
                (later, DAYS[-1].isoformat()),
            )
    con.commit()
    con.close()
    assert go(args, tmp_path / "b") == 0
    a, b = files(tmp_path / "a"), files(tmp_path / "b")
    for name in ("picks.csv", "trades.csv", "daily.csv"):
        assert a[name] == b[name]
    tables = [json.loads(x["tables.json"]) for x in (a, b)]
    latest = [t["source"].pop("latest") for t in tables]
    assert latest[1] > latest[0] and tables[0] == tables[1]


def test_a_list_unlike_1842_s_stops_the_run(args, tmp_path, capsys):
    folder = moved(tmp_path)
    args[-1] = str(folder)
    path = folder / "1842" / tool.LISTS_FILE
    stored = json.loads(path.read_text("utf-8"))
    stored["days"][-1][2] = stored["days"][-1][2][::-1] + [99]
    path.write_text(json.dumps(stored), encoding="utf-8")
    assert go(args, tmp_path / "a") == 3  # the file is not SHA256SUMS'
    assert "SHA256SUMS" in capsys.readouterr().out
    walks.sums(folder / "1842", [tool.LISTS_FILE])
    assert go(args, tmp_path / "b") == 3
    assert "not #1842's list" in capsys.readouterr().out
    assert files(tmp_path / "b") == {}


@pytest.mark.parametrize("key", ["win_rate", "expectancy", "max_drawdown"])
def test_a_published_number_unlike_ours_stops_before_a_window(
    key, args, tmp_path, capsys, monkeypatch
):
    folder = moved(tmp_path)
    args[-1] = str(folder)
    path = folder / "1697" / tool.GRID_FILE
    grid = json.loads(path.read_text("utf-8"))
    cell = grid["segments"]["used"]["pools"]["candidate_pool"]["20"]["top5"]["all"]
    cell[key] += 1e-6
    path.write_text(json.dumps(grid), encoding="utf-8")
    walks.sums(folder / "1697", [tool.GRID_FILE])
    asked, real = [], tool.trade
    monkeypatch.setattr(
        tool, "trade", lambda *a: asked.append((a[2], len(a[1]))) or real(*a)
    )
    assert go(args, tmp_path / "a") == 3
    assert f"#1697's {key}" in capsys.readouterr().out
    assert asked == [("TZW", 2)]  # the published cell only
    assert files(tmp_path / "a") == {}


def test_a_published_figure_written_otherwise_stops_before_a_window(
    args, tmp_path, capsys, monkeypatch
):
    """Every unrounded value is the same; only the figure as published is not."""

    args[-1] = str(moved(tmp_path))
    monkeypatch.setattr(tool, "PUBLISHED", {**tool.PUBLISHED, "win_rate": "99.9%"})
    asked, real = [], tool.trade
    monkeypatch.setattr(
        tool, "trade", lambda *a: asked.append((a[2], len(a[1]))) or real(*a)
    )
    assert go(args, tmp_path / "a") == 3
    assert "is not the published" in capsys.readouterr().out
    assert asked == [("TZW", 2)]
    assert files(tmp_path / "a") == {}


def test_a_hash_that_is_not_the_frozen_one_is_refused(args, tmp_path, monkeypatch):
    args[-1] = str(moved(tmp_path))
    assert tool.source_problems() == []
    monkeypatch.setitem(tzp.ZONES["trend"], "hold", 11)
    assert any("definitions_sha256" in p for p in tool.source_problems())
    assert go(args, tmp_path / "a") == 2
    assert not (tmp_path / "a").exists()


def test_the_definitions_are_pinned():
    assert tool.definitions_sha256() == DEFINITIONS_SHA256
