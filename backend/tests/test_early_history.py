"""early_history (#1950): FinMind's TPEx institutions only before the official
table and never as a 0, the early trades all due before the explore segment,
nothing after T, the table fixed beforehand, and the published cells first."""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import json
import math
import random
import shutil
import sqlite3
import statistics
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

_BASE = Path(__file__).resolve().parent / "test_rank_ablation.py"
_spec = importlib.util.spec_from_file_location("_early_base", _BASE)
abl = importlib.util.module_from_spec(_spec)
sys.modules["_early_base"] = abl
_spec.loader.exec_module(abl)
walks, copy_db = abl.base, abl.copy_db
base, bb, pr, lib = walks.base, abl.bb, abl.pr, walks.lib
tool = walks._tool("early_history")

OFFICIAL = date(2014, 12, 1)
DEFINITIONS_SHA256 = "3c56e8cd169fad56af7c844a4b6b4fa7e66d8ac948d720c1ebe42d34c1d761ae"


# --- the TPEx institutions ------------------------------------------------------------------


def finmind(rows, available=None):
    con = sqlite3.connect(":memory:")
    con.execute(
        "create table finmind_institutional_daily (instrument_id, trading_date, "
        "available_date, foreign_net_shares, trust_net_shares, dealer_net_shares)"
    )
    con.executemany(
        "insert into finmind_institutional_daily values (?, ?, ?, ?, ?, ?)",
        [(n, d.isoformat(), (available or d).isoformat(), *v) for n, d, *v in rows],
    )
    return con


@pytest.fixture
def panel(monkeypatch):
    """1 on TWSE and 2 on TPEx, 30 sessions around 2014-12-01 (the 20th); the
    official values are 7 (TWSE every day, TPEx from the first official day)."""

    monkeypatch.setattr(base, "DAY0", OFFICIAL - timedelta(days=19))
    before = [None] * 19
    items = [
        base.series(1, [50.0] * 30, foreign=[7.0] * 30),
        base.series(2, [50.0] * 30, foreign=[*before, *[7.0] * 11]),
    ]
    out = base.panel_of(items)
    out.symbols[2] = ("TPEx", "S2", "")
    return out


def foreign(panel, name):
    return list(panel.series[name].chips["foreign_buy"])


def day(at):
    return OFFICIAL + timedelta(days=at - 19)


def test_finmind_is_read_only_before_the_official_days_and_a_gap_stays_missing(panel):
    twse = foreign(panel, 1)
    con = finmind(
        [
            (2, day(16), 100, 5, None),
            (2, day(17), 0, None, None),
            (2, day(18), None, 9, 9),
            (2, day(19), 999, 999, 999),  # 2014-12-01: the official value stays
            (2, day(20), 999, 999, 999),
        ]
    )
    counts = tool.overlay(con, panel)
    got = foreign(panel, 2)
    assert all(math.isnan(v) for v in got[:16])  # no row: missing, not 0
    assert got[16:18] == [100.0, 0.0]  # a 0 FinMind lists is a 0
    assert math.isnan(got[18])  # a row without the foreign group
    assert got[19:] == [7.0] * 11
    assert foreign(panel, 1) == twse
    chips = panel.series[2].chips
    assert chips["trust_buy"][16] == 5.0 and math.isnan(chips["dealer_buy"][16])
    assert counts == {
        "bars": 19, "rows": 3, "without_foreign": 1, "without_trust_or_dealer": 2,
    }  # fmt: skip


def test_a_day_without_a_row_leaves_the_stock_without_a_ratio(panel):
    def ratios(missing, at):
        rows = [(2, day(k), 100, 0, 0) for k in range(10, 19) if k != missing]
        tool.overlay(finmind(rows), panel)
        sessions = panel.sessions[: at + 1]
        bars = {2: bb.bars_of(panel.series[2], sessions)}
        return bb.ratios_of(panel, [2], sessions, bars, base.cp.DEFAULT_CONFIG)

    assert ratios(17, 20) == {}
    for values in panel.series[2].chips.values():
        for at in range(19):
            values[at] = math.nan
    # T 2014-12-02: three FinMind days and two official ones.
    assert ratios(None, 20)[2][0] == pytest.approx((3 * 100 + 2 * 7) / 20e6)


def test_the_overlay_refuses_what_it_must_not_replace_or_know(panel):
    with pytest.raises(tool.EarlyError, match="not a TPEx stock"):
        tool.overlay(finmind([(1, day(5), 1, 1, 1)]), panel)
    with pytest.raises(tool.EarlyError, match="available on"):
        tool.overlay(finmind([(2, day(5), 1, 1, 1)], available=day(6)), panel)
    panel.series[2].chips["foreign_buy"][3] = 1.0
    with pytest.raises(tool.EarlyError, match="an official"):
        tool.overlay(finmind([]), panel)


def test_nothing_after_t_moves_t_s_list(monkeypatch):
    """FinMind's rows and the bars of the days after T change nothing on T."""

    n = base.N + 3
    monkeypatch.setattr(base, "DAY0", OFFICIAL - timedelta(days=n + 5))

    def lists(change):
        panel = base.build_panel()
        panel.symbols[4] = ("TPEx", "S4", "")
        panel.series[4].chips["foreign_buy"][:] = base.array(
            "d", [math.nan] * len(panel.sessions)
        )
        at = len(panel.sessions) - 3
        rows = [(4, panel.sessions[k], 400_000, 0, 0) for k in range(at - 4, at + 1)]
        if change:
            rows += [(4, d, -9_999_999, 0, 0) for d in panel.sessions[at + 1 :]]
            for item in panel.series.values():
                for later in range(at + 1, len(item.dates)):
                    item.close[later] = item.high[later] = 999.0
                    item.volume[later] = 9e9
        tool.overlay(finmind(rows), panel)
        got = bb.rebuild_day(panel, list(panel.sessions), at, None)
        return [
            tool.ra.rows_of(getattr(got, bb._attr(pool)), pool) for pool in tool.MAIN
        ]

    before = lists(False)
    assert [r[0] for r in before[0]] == [4] and lists(True) == before


# --- the segment -----------------------------------------------------------------------------------


def test_the_dates_are_the_approved_ones():
    assert tool.OFFICIAL_FIRST == OFFICIAL
    assert tool.EARLY_LAST == bb.FIRST_T - timedelta(days=1) == date(2014, 12, 4)
    assert tool.FIRST == {
        "short_pool": date(2012, 5, 8),
        "candidate_pool": date(2013, 2, 18),
    }
    assert tool.MAIN == {"short_pool": 5, "candidate_pool": 20}
    assert (tool.HOLDS, tool.TOP, tool.FAMILY) == ((5, 10, 20), 5, 2)


def names_by_day(market, rng, count):
    return {d: rng.sample(range(1, 10), 7) for d in market.panel.sessions[:count]}


@pytest.mark.parametrize("hold", tool.HOLDS)
def test_every_trade_is_due_by_the_last_early_session(hold):
    market, rng = walks.walk()
    panel = market.panel
    end = 45  # sessions after it belong to the next segment
    asked = []

    def quote(name, s):
        asked.append(s)
        return market.quote(name, s)

    names = names_by_day(market, rng, end)
    got = tool.trade(panel, names, {}, quote, end, hold)
    assert got.dates[-1] == panel.sessions[end] and max(asked) == end
    assert got.block["last_list_date"] == panel.sessions[end - hold].isoformat()
    assert got.block["list_dates"] == end - hold + 1
    # The list dates' own bounds: bought by the segment's last session.
    days = tool.list_days(panel, panel.sessions[3], panel.sessions[end])
    assert (days[0], days[-1]) == (panel.sessions[3], panel.sessions[end - 1])


def test_the_trades_are_the_baseline_s():
    market, rng = walks.walk()
    panel = market.panel
    end = len(panel.sessions) - 1
    names = names_by_day(market, rng, end)
    days = [
        bb.Day(d, [bb.Pick(n, r, ()) for r, n in enumerate(ids)], [], {}, "")
        for d, ids in names.items()
    ]
    part = bb.baseline(market, days, {}, end, {}, holds={"short_pool": (5,)})
    got = tool.trade(panel, names, {}, market.quote, end, 5)
    for key in ("top5", "pool"):
        theirs = part["variants"][f"short_pool:K5:{key}"]
        assert got.series[key] == theirs["_returns"]
        assert got.series["taiex"] == theirs["_taiex"]
        block = got.block["lists"][key]["trades"]
        assert block == {k: theirs["all"][k] for k in block}
    x = tool.compared(got.series, 5)["less_pool"]["main"]["mean"]
    theirs = part["variants"]["short_pool:K5:top5"]["all"]["vs_pool"]["daily_mean"]
    assert x == pytest.approx(theirs, abs=1e-15)


def test_the_three_holds_share_every_buy():
    market, rng = walks.walk()
    panel, end = market.panel, 60
    names = names_by_day(market, rng, end)
    got = tool.batch(panel, names, {}, market.quote, end)
    assert got["list_dates"] == end - 20 + 1
    assert {b["trades"]["trades"] for b in got["holds"].values()} == {got["bought"]}
    # K = 5 by hand: T+1's open to the 5th close, a round trip off, less the pool's.
    factor, less = tool.mb.cost_factor(), []
    for at in range(end - 19):
        values = {}
        for name in names[panel.sessions[at]]:
            item = panel.series[name]
            if market.quote(name, at + 1).locked_up:
                continue
            sale = at + 5
            price = item.close[sale]
            while market.quote(name, sale).locked_down:
                sale += 1
                price = item.open[sale]
            values[name] = price / item.open[at + 1] * factor - 1
        top = [n for n in names[panel.sessions[at]][:5] if n in values]
        less.append(
            statistics.fmean(values[n] for n in top) - statistics.fmean(values.values())
        )
    mean = got["holds"]["5"]["less_pool"]["main"]["mean"]
    assert mean == pytest.approx(statistics.fmean(less))


# --- the table fixed beforehand -----------------------------------------------------------------------


def both(mean, joint, wide=None):
    def one(half):
        return {"mean": mean, "joint_low": mean - half, "joint_high": mean + half}

    return {"main": one(joint), "wide": one(joint if wide is None else wide)}


def test_the_outcomes():
    assert tool.outcome(0.01, both(-2.0, 1.0)) == "behind"  # whatever E is
    assert tool.outcome(0.01, both(-2.0, 1.0, 3.0)) == "unsupported"  # one length
    assert tool.outcome(0.01, both(-0.5, 1.0)) == "unsupported"
    assert tool.outcome(0.01, both(0.5, 1.0)) == "ahead"
    assert tool.outcome(-0.01, both(0.5, 0.1)) == "unsupported"
    assert tool.outcome(0.0, both(0.5, 0.1)) == "unsupported"
    thin = {"main": {"mean": -1.0, "thin": True}, "wide": {"mean": -1.0, "thin": True}}
    assert tool.outcome(0.01, thin) == "unsupported"


def test_the_explore_segment_is_a_column_of_its_own():
    rng = random.Random(3)

    def part(first, count):
        dates = [first + timedelta(days=k) for k in range(count)]
        series = {
            k: [rng.gauss(0, 0.01) for _ in dates] for k in ("top5", "pool", "taiex")
        }
        return tool.Traded(dates, series, [rng.gauss(0, 0.05) for _ in dates], {})

    early, later = part(date(2013, 1, 1), 150), part(date(2014, 12, 8), 250)
    got = tool.together(early, later, 5)
    assert got["trades"]["expectancy"] == pytest.approx(
        statistics.fmean([*early.closed, *later.closed])
    )
    gaps = [
        a - b
        for p in (early, later)
        for a, b in zip(p.series["top5"], p.series["pool"])
    ]
    assert got["less_pool"]["main"]["days"] == 400
    assert got["less_pool"]["main"]["mean"] == pytest.approx(statistics.fmean(gaps))
    with pytest.raises(tool.EarlyError, match="share a session"):
        tool.together(part(date(2014, 12, 1), 8), later, 5)


# --- the command, on #1604's fixture moved to the edge of two segments -----------------------------------


DAYS = base.trading_days(base.SESSIONS)


@pytest.fixture
def early_args(copy_db, tmp_path, monkeypatch):
    """List dates 240–248 are early, those from 250 the published segment.
    Stock 4 is on TPEx: FinMind's rows to 245, official ones from 246, so the
    published segment's first five days are official, as 2014-12-01 to 12-05."""

    monkeypatch.setattr(
        lib._load("backtest_research"), "daily_window_problem", lambda now: None
    )
    db = tmp_path / "db" / "stock.db"
    db.parent.mkdir()
    shutil.copy(copy_db, db)
    con = sqlite3.connect(db)
    con.execute("update instruments set exchange = 'TPEx' where id = 4")
    con.execute(
        "delete from chip_snapshots where instrument_id = 4 and trading_date < ?",
        (DAYS[246].isoformat(),),
    )
    con.executemany(
        "insert into finmind_institutional_daily (instrument_id, trading_date, "
        "foreign_net_shares, trust_net_shares, dealer_net_shares, available_date, "
        "source, raw_payload_id, collected_at) values (4, ?, 90000, 1, 1, ?, "
        "'finmind', 1, ?)",
        [(d.isoformat(), d.isoformat(), base.STAMP) for d in DAYS[236:246]],
    )
    con.commit()
    con.close()
    for name, value in (
        ("OFFICIAL_FIRST", DAYS[246]),
        ("FIRST", {"short_pool": DAYS[240], "candidate_pool": DAYS[242]}),
        ("EARLY_LAST", DAYS[249]),
        ("CHECKED", "used"),
        ("HOLDS", (1, 2)),
        ("MAIN", {"short_pool": 1, "candidate_pool": 2}),
        ("DECISION", "approved"),
        ("CHUNK", 3),
    ):
        monkeypatch.setattr(tool, name, value)
    monkeypatch.setattr(bb, "FIRST_T", DAYS[250])
    # The published files, from #1604's own path on the same database.
    monkeypatch.setenv("STOCK_DATA_DIR", "/nowhere")
    built = bb.rebuild_range(db, tmp_path / "base", DAYS[250])
    lists = tmp_path / "1842"
    (lists / "run1" / "lists").mkdir(parents=True)
    rows = [
        [d.day.isoformat(), bb.selected_ids(d.short), bb.selected_ids(d.candidate)]
        for d in built.days
    ]
    for segment, stored in (("explore", []), ("used", rows)):
        (lists / f"run1/lists/{segment}.json").write_text(json.dumps({"days": stored}))
    walks.sums(lists, [f"run1/lists/{s}.json" for s in ("explore", "used")])
    part = bb.baseline(
        built.market, built.days, built.statuses, built.ends["used"], {},
        holds={pool: (1, 2) for pool in tool.MAIN},
    )["variants"]  # fmt: skip
    names = [f"run1/daily/used-{p}-K{k}.csv" for p in tool.MAIN for k in (1, 2)]
    for issue in ("1896", "1905"):
        (tmp_path / issue / "run1" / "daily").mkdir(parents=True)
        for pool in tool.MAIN:
            for hold in (1, 2):
                top, whole = (part[f"{pool}:K{hold}:{k}"] for k in ("top5", "pool"))
                tool.mg.write_rows(
                    tmp_path / issue / f"run1/daily/used-{pool}-K{hold}.csv",
                    ["date", "list_net", "pool_net"],
                    [
                        [d.isoformat(), a, b]
                        for d, a, b in zip(
                            top["_dates"], top["_returns"], whole["_returns"]
                        )
                    ],
                )
        walks.sums(tmp_path / issue, names)
    return ["--db", str(db), "--min-free-gb", "0", "--lists", str(lists),
            "--evidence", str(tmp_path)]  # fmt: skip


def test_the_run_twice_writes_the_same_bytes(early_args, tmp_path):
    db = Path(early_args[1])
    before = hashlib.sha256(db.read_bytes()).hexdigest()
    outs = [tmp_path / "a", tmp_path / "b"]
    for out, jobs in zip(outs, ("1", "3")):
        assert (
            walks.command(tool, [*early_args, "--jobs", jobs, "--out", str(out)]) == 0
        )
    written = sorted(
        str(p.relative_to(outs[0])) for p in outs[0].rglob("*")
        if p.is_file() and p.name != "timings.json" and "raw" not in p.parts
    )  # fmt: skip
    cells = [f"{pool}-K{hold}" for pool in tool.MAIN for hold in (1, 2)]
    assert set(written) == {
        "summary.md", "ranks/early.json", "ranks/used.json",
        *(f"cells/{c}.json" for c in cells), *(f"daily/{c}.csv" for c in cells),
        *(f"batch/{pool}.json" for pool in tool.MAIN),
    }  # fmt: skip
    for name in written:
        assert (outs[0] / name).read_bytes() == (outs[1] / name).read_bytes()
    assert hashlib.sha256(db.read_bytes()).hexdigest() == before
    for name in cells:
        with (outs[0] / f"daily/{name}.csv").open(encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        first = 241 if name.startswith("short") else 243
        assert rows[0]["date"] == DAYS[first].isoformat()
        assert rows[-1]["date"] == DAYS[249].isoformat()  # before the next segment
        cell = json.loads((outs[0] / f"cells/{name}.json").read_text("utf-8"))
        gaps = [float(r["top5"]) - float(r["pool"]) for r in rows]
        assert cell["less_pool"]["main"]["mean"] == statistics.fmean(gaps)
        assert ("outcome" in cell) == cell["main"]
    # FinMind's rows put stock 4 on the early lists.
    ranks = json.loads((outs[0] / "ranks/early.json").read_text("utf-8"))["days"]
    assert any("chips_top20" in r[1] for row in ranks for r in row[1] if r[0] == 4)
    assert walks.command(tool, [*early_args, "--out", str(outs[0])]) == 3


@pytest.mark.parametrize("which", ["1842", "1896", "1905"])
def test_a_published_cell_unlike_ours_stops_before_the_early_trades(
    which, early_args, tmp_path
):
    folder = tmp_path / which
    if which == "1842":
        path = folder / "run1/lists/used.json"
        stored = json.loads(path.read_text("utf-8"))
        stored["days"][-1][1] = stored["days"][-1][1][::-1] + [2]
        path.write_text(json.dumps(stored))
        names = [f"run1/lists/{s}.json" for s in ("explore", "used")]
    else:
        path = folder / "run1/daily/used-candidate_pool-K2.csv"
        lines = path.read_text("utf-8").splitlines()
        day_, mine, pool = lines[-1].split(",")
        lines[-1] = ",".join(
            [day_, "0.5", pool] if which == "1896" else [day_, mine, "0.5"]
        )
        path.write_text("\n".join(lines) + "\n")
        names = [f"run1/daily/used-{p}-K{k}.csv" for p in tool.MAIN for k in (1, 2)]
    out = tmp_path / "out"
    assert walks.command(tool, [*early_args, "--out", str(out)]) == 3  # its sha256
    walks.sums(folder, names)
    assert walks.command(tool, [*early_args, "--out", str(out)]) == 3
    assert not (out / "cells").exists() and not (out / "daily").exists()


def test_the_inventory_trades_nothing(early_args, tmp_path, monkeypatch):
    def refused(*args, **kwargs):
        raise AssertionError("a return was computed")

    monkeypatch.setattr(tool.pr, "simulate", refused)
    monkeypatch.setattr(tool, "DECISION", "")
    out = tmp_path / "inventory"
    args = [*early_args[:-2], "--out", str(out)]
    assert walks.command(tool, [*args, "--inventory"]) == 0
    found = json.loads((out / "inventory.json").read_text("utf-8"))
    short = found["pools"]["short_pool"]
    (year,) = short["years"].values()
    assert year["list_dates"] == 9  # 240 to 248: bought by 249
    assert year["universe"]["TPEx"] == {
        "stocks_a_day": 1.0, "missing_today": 0.0, "without_a_ratio": 0.0,
        "trust_or_dealer_missing": 0.0,
    }  # fmt: skip
    # Without FinMind stock 4 has no other source: it leaves every top 5.
    assert short["without_finmind"]["all"]["days_changed"] == 9
    assert not (out / "cells").exists()
    # The returns stay shut until the definitions are approved.
    assert walks.command(tool, [*early_args, "--out", str(tmp_path / "no")]) == 3


def test_the_command_refuses_production(copy_db, monkeypatch, capsys):
    monkeypatch.setenv("STOCK_DATA_DIR", str(copy_db.parent))
    args = ["--db", str(copy_db), "--out", "x", "--lists", "y", "--inventory",
            "--min-free-gb", "0"]  # fmt: skip
    assert tool.main(args) == 2
    assert "refused" in json.loads(capsys.readouterr().out)


def test_the_definitions_are_the_approved_ones():
    """The ones of 決定 8128191444 and of the published run."""

    assert tool.definitions_sha256() == DEFINITIONS_SHA256
