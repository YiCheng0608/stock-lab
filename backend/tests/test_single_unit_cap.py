"""single_unit_cap (#1997): the 19-date window and its edge, who moves up, a
pool all in hand, each segment from empty, a name not bought still in hand, the
issue's table at its bounds, the checks first and nothing outside a segment."""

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
_spec = importlib.util.spec_from_file_location("_single_unit_base", _BASE)
walks = importlib.util.module_from_spec(_spec)
sys.modules["_single_unit_base"] = walks
_spec.loader.exec_module(walks)
base, bb, pr, lib = walks.base, walks.bb, walks.pr, walks.lib
copy_db, allowed, inputs = walks.copy_db, walks.allowed, walks.inputs
tool = walks._tool("single_unit_cap")
fw, zh = tool.fw, tool.zh

DEFINITIONS_SHA256 = "50c7b5d7a68971e762eba99259fa8eb3556d32a83e1ea5c603e66d5bd3a510a6"
DAYS = base.trading_days(base.SESSIONS)
COST = (1 - 0.0005) * (1 - 0.001425 - 0.003) / ((1 + 0.0005) * (1 + 0.001425))


def tops(pools):
    return [order[: tool.TOP] for order, _ in tool.capped(pools)]


def listed(panel, pools, start=0):
    return [
        tool.ListDay(panel.sessions[start + at], list(pool), {"now": list(pool), "cap": o}, f)
        for at, (pool, (o, f)) in enumerate(zip(pools, tool.capped(pools)))
    ]  # fmt: skip


def flat(stocks=12, sessions=90, price=100.0):
    return base.market_of(
        [base.series(name, [price] * sessions) for name in range(1, stocks + 1)]
    )


# --- the capped list ---------------------------------------------------------------------


def test_the_definitions_are_the_issue_s():
    assert (tool.TOP, tool.HOLD) == (5, 20)
    assert tool.SPANS == {
        "explore": (date(2014, 12, 5), date(2019, 12, 31)),
        "used": (date(2024, 9, 30), date(2026, 11, 13)),
    }
    assert tool.BLOCKS == {"main": 20, "wide": 60} and tool.LISTED_BLOCK == 40
    assert tool.BOUND == pytest.approx(0.00017)
    assert (tool.CALMER, tool.POOL_GAP) == (0.05, -0.05)
    flags = {a for x in tool._parser()._actions for a in x.option_strings}
    assert flags == {
        "-h", "--help", "--db", "--out", "--evidence", "--check", "--min-free-gb",
    }  # fmt: skip


def test_a_name_is_free_again_on_the_twentieth_list_date():
    # 1 leads every pool; the others are new names each date.
    pools = [[1, *range(100 * d, 100 * d + 6)] for d in range(1, 43)]
    got = tops(pools)
    assert [at for at, names in enumerate(got) if 1 in names] == [0, 20, 40]
    # 19 dates after it is still in hand: the sixth rank moves up.
    assert got[19] == pools[19][1:6] and got[20] == pools[20][:5]


def test_the_next_ranks_move_up_in_order_and_the_segment_starts_empty():
    pool = list(range(1, 13))
    got = tool.capped([pool, pool, pool])
    assert got[0] == (pool, 0)
    assert got[1][0][:5] == [6, 7, 8, 9, 10] and got[1][1] == 0
    # 11 and 12 are free; the held ones follow in rank order, three of them.
    assert got[2][0][:5] == [11, 12, 1, 2, 3] and got[2][1] == 3
    assert got[2][0] == [11, 12, *range(1, 11)]
    # It is the capped list that holds, not the list as it is: 6 to 10 came in
    # on the second date only.
    assert tops([pool, pool, [1, 6, 20, 21, 22, 23, 24]])[2] == [20, 21, 22, 23, 24]
    # A second call knows nothing of the first.
    assert tool.capped([pool])[0] == (pool, 0)


def test_a_pool_all_in_hand_is_filled_by_rank_and_counted():
    got = tool.capped([[3, 1, 2]] * 2)
    assert got == [([3, 1, 2], 0), ([3, 1, 2], 3)]
    panel = flat().panel
    days = listed(panel, [list(range(1, 6)), [5, 4, 3, 2, 1]])
    facts = tool.list_facts(days)
    assert facts["filled_dates"] == 1 and facts["swapped"] == 0
    assert facts["places"] == 10 and facts["deepest_rank"] == 5


def test_the_stored_rows_are_the_segment_s_and_in_order(monkeypatch):
    monkeypatch.setitem(tool.SPANS, "used", (DAYS[0], DAYS[9]))
    row = lambda at, pool=(1, 2): [DAYS[at].isoformat(), [9], list(pool)]  # noqa: E731
    days = tool.days_of([row(0), row(1)], "used")
    assert days[0].names("now") == [1, 2] and days[1].filled == 2
    for rows, text in (
        ([row(1), row(0)], "not in order"),
        ([row(1)], "not the segment"),
        ([row(0), row(10)], "not the segment"),
        ([row(0, (1, 1))], "a name twice"),
        ([row(0, ())], "an empty pool"),
    ):
        with pytest.raises(tool.CapError, match=text):
            tool.days_of(rows, "used")


def test_the_lists_are_checked_against_the_risk_run():
    facts = tool.list_facts(
        listed(flat().panel, [list(range(1, 13)), list(range(1, 13))])
    )
    assert (facts["swapped"], facts["median_rank"], facts["deepest_rank"]) == (
        5,
        5.5,
        10,
    )
    head = f"[used] 名單日 2（{facts['first_list_date']}～x），比較\n  最大 8 份；"
    line = "換掉的名額 50.0%；買進名次 中位 5.5、最大 10；整池都買過的日子 0"
    assert tool.against_risk(facts, head + line) == line
    for text in (head + line.replace("50.0", "50.1"), line, head + line + "1"):
        with pytest.raises(tool.CapError, match="single.py"):
            tool.against_risk(facts, text)


# --- the trades -------------------------------------------------------------------------------


def test_a_name_not_bought_is_still_in_hand():
    """1 is locked at the limit on its buy session: not bought, and skipped the
    next date all the same."""

    closes = {n: [100.0] * 60 for n in range(1, 13)}
    opens = {n: [100.0] * 60 for n in closes}
    closes[1] = opens[1] = [100.0] + [110.0] * 59
    market = base.market_of(
        [base.series(n, c, opens=opens[n]) for n, c in closes.items()]
    )
    pool = list(range(1, 13))
    days = listed(market.panel, [pool, pool])
    got = tool.trade(market, days, "cap", {}, market.quote, 59)
    fills = got.block["fills"]
    assert (fills["due"], fills["bought"], fills["limit_up"]) == (10, 9, 1)
    bought = {(p.bought, p.instrument_id) for p in got.positions}
    assert bought == {(1, n) for n in range(2, 6)} | {(2, n) for n in range(6, 11)}


def test_a_name_gone_before_its_buy_is_replaced_and_stays_in_hand():
    market = flat()
    position = zh.positions_of(market.panel)
    pool = list(range(1, 13))
    days = listed(market.panel, [pool, pool], start=3)
    ended = {2: (3, 100.0)}
    got = tool.trade(market, days, "cap", ended, market.quote, 89)
    fills = got.block["fills"]
    assert (fills["due"], fills["bought"], fills["gone_before_buy"]) == (11, 10, 1)
    # 6 takes 2's place on the first date and is listed the next: counted.
    assert got.listed[4] == [1, 3, 4, 5, 6] and got.listed[5] == [6, 7, 8, 9, 10]
    assert tool.replaced(days, position, ended) == {
        "now": {"gone_before_buy": 2, "moved_up": 2, "listed_again": 0},
        "cap": {"gone_before_buy": 1, "moved_up": 1, "listed_again": 1},
    }
    assert fills["duplicate_holds"] == 1


def test_the_list_as_it_is_is_the_grid_s_own_baseline():
    market, rng = walks.walk(sessions=80)
    panel, asked = market.panel, []

    def quote(name, s):
        asked.append(s)
        return market.quote(name, s)

    pools = [rng.sample(range(1, 10), 7) for _ in range(30)]
    days = listed(panel, pools, start=10)
    got = tool.trade(market, days, "now", {}, quote, 59)
    assert (min(asked), max(asked)) == (11, 59)
    with pytest.raises(tool.CapError, match="not due"):
        tool.trade(market, days, "now", {}, market.quote, 58)
    items = [
        bb.Day(d.day, [], [bb.Pick(n, r, ()) for r, n in enumerate(d.pool, 1)], {}, "")
        for d in days
    ]
    whole = bb.baseline(
        market, items, {}, 59, {}, holds={"candidate_pool": (20,)}
    )["variants"]  # fmt: skip
    top, pool = (whole[f"candidate_pool:K20:{key}"] for key in ("top5", "pool"))
    assert got.returns["list"] == top["_returns"]
    assert got.returns["pool"] == pool["_returns"]
    assert got.block["max_drawdown"] == top["all"]["max_drawdown"]
    assert got.block["less_pool"] == top["all"]["vs_pool"]
    assert got.block["daily_stdev"] == statistics.stdev(top["_returns"])
    cap = tool.trade(market, days, "cap", {}, market.quote, 59)
    assert cap.returns["pool"] == got.returns["pool"]
    assert cap.returns["list"] != got.returns["list"]


def test_the_two_sides_of_a_swap_by_hand():
    closes = {n: [100.0] * 60 for n in range(1, 13)}
    # Bought on session 2 and sold on 21: 1 is taken out, 6 moves up.
    closes[1][21], closes[6][21] = 109.0, 95.0
    items = [base.series(n, c, opens=[100.0] * 60) for n, c in closes.items()]
    market = base.market_of(items)
    days = listed(market.panel, [[1, 2, 3, 4, 5], [1, 7, 8, 9, 10, 6]])
    now, cap = (
        tool.trade(market, days, arm, {}, market.quote, 59) for arm in tool.ARMS
    )
    got = tool.swaps(now, cap, market.quote)
    assert (got["out"]["listed"], got["in"]["listed"]) == (1, 1)
    assert got["out"]["trades"]["expectancy"] == pytest.approx(1.09 * COST - 1)
    assert got["in"]["trades"]["expectancy"] == pytest.approx(0.95 * COST - 1)
    assert got["out"]["trades"]["win_rate"] == 1.0


# --- the table fixed beforehand ------------------------------------------------------------------


def arm(drawdown=-0.30, stdev=0.01, pool=-0.30):
    return {"max_drawdown": drawdown, "daily_stdev": stdev,
            "pool": {"max_drawdown": pool}}  # fmt: skip


def gap(mean=0.0, high=0.001, wide=0.001):
    return {"main": {"mean": mean, "high": high}, "wide": {"mean": mean, "high": wide}}


def judged(cap=None, **known):
    return tool.points(arm(), cap or arm(stdev=0.009), gap(**known))


def test_each_point_at_its_bound():
    assert all(judged()["holds"].values())
    # As deep as the list as it is: not deeper.
    assert not judged(arm(-0.300001, 0.009))["holds"]["not_deeper"]
    # Exactly 5 points under the pool is not "under 5 points".
    at = judged(arm(-0.30, 0.009, pool=-0.25))
    assert at["values"]["near_pool"] == -0.05 and not at["holds"]["near_pool"]
    assert judged(arm(-0.30, 0.009, pool=-0.2501))["holds"]["near_pool"]
    # Exactly 5 % lower is enough.
    assert judged(arm(stdev=0.0095))["holds"]["calmer"]
    assert not judged(arm(stdev=0.009501))["holds"]["calmer"]
    assert judged(mean=-0.00017)["holds"]["not_worse"]
    assert not judged(mean=-0.000171)["holds"]["not_worse"]
    # The two blocks both under 0; touching it is not under.
    assert judged(high=-1e-9, wide=-1e-9)["behind"]
    assert not judged(high=-1e-9, wide=0.0)["behind"]
    assert not judged(high=0.0, wide=-1e-9)["behind"]
    with pytest.raises(tool.CapError, match="too few days"):
        tool.points(arm(), arm(), {"main": {"mean": 0.0}, "wide": {"mean": 0.0}})


def test_the_place_is_the_first_row_that_holds():
    good, worse = judged(), judged(high=-1e-6, wide=-1e-6)
    assert all(worse["holds"].values())
    assert tool.place({"explore": good, "used": good}) == 2
    assert tool.place({"explore": good, "used": worse}) == 1  # either segment
    assert tool.place({"explore": worse, "used": good}) == 1
    rough = judged(arm(stdev=0.0099))
    assert tool.place({"explore": good, "used": rough}) == 3  # both are needed
    assert tool.place({"explore": rough, "used": good}) == 3


def test_the_difference_is_the_capped_less_the_list_as_it_is():
    now, cap = [0.0] * 200, [0.001, 0.003] * 100
    got = tool.difference(now, cap)
    assert got["main"]["mean"] == pytest.approx(0.002)
    assert [got[key]["block"] for key in ("main", "wide", "listed")] == [20, 60, 40]
    # One comparison: the family's interval is the plain 95 % one.
    assert got["main"]["joint_low"] == pytest.approx(got["main"]["low"])


# --- the command on #1604's fixture -----------------------------------------------------------------


@pytest.fixture
def args(inputs, tmp_path, monkeypatch):
    """The fixture's list dates 240 and 241 stand for both segments, a window
    each; 1697, 1842 and 1993 as their own tools write them."""

    db = tmp_path / "db" / "stock.db"
    db.parent.mkdir()
    shutil.copy(inputs[1], db)
    folder = tmp_path / "evidence"
    folder.mkdir()
    for name in ("1842", "1697"):
        (tmp_path / name).rename(folder / name)
    grid_path = folder / "1697" / tool.GRID_FILE
    grid = json.loads(grid_path.read_text("utf-8"))
    top = grid["segments"]["used"]["pools"]["candidate_pool"]["20"]["top5"]["all"]
    monkeypatch.setattr(zh, "PUBLISHED", {
        "win_rate": zh.ec._pct(top["win_rate"], 1),
        "expectancy": zh.ec._pct(top["expectancy"]),
        "max_drawdown": zh.ec._pct(top["max_drawdown"]),
    })  # fmt: skip
    monkeypatch.setattr(zh, "LAST", DAYS[-1])
    monkeypatch.setattr(zh, "WINDOW", 1)
    common = ["--db", str(db), "--min-free-gb", "0", "--evidence", str(folder)]
    stored = folder / "1993" / "out" / "run1"
    # Its --out may not be inside --evidence.
    assert walks.command(zh, [*common, "--out", str(tmp_path / "zones")]) == 0
    stored.mkdir(parents=True)
    shutil.copy(tmp_path / "zones" / "tables.json", stored)
    walks.sums(folder / "1993", [tool.WINDOWS_FILE])
    # The fixture has no explore segment: the used one's, twice.
    grid["segments"]["explore"] = grid["segments"]["used"]
    write(folder, "1697", tool.GRID_FILE, grid)
    lists = folder / "1842" / tool.mb.LISTS
    shutil.copy(lists / "used.json", lists / "explore.json")
    walks.sums(folder / "1842", [f"{tool.mb.LISTS}/{s}.json" for s in tool.SEGMENTS])
    rows = json.loads((lists / "used.json").read_text("utf-8"))["days"]
    span = (date.fromisoformat(rows[0][0]), DAYS[-1])
    for segment in tool.SEGMENTS:
        monkeypatch.setitem(tool.SPANS, segment, span)
    risk = folder / tool.RISK
    risk.mkdir(parents=True)
    facts = tool.list_facts(tool.days_of(rows, "used"))
    line = (
        f"名單日 {facts['list_dates']}（{facts['first_list_date']}～\n"
        f"換掉的名額 {100 * facts['swapped'] / facts['places']:.1f}%；買進名次 中位 "
        f"{facts['median_rank']}、最大 {facts['deepest_rank']}；"
        f"整池都買過的日子 {facts['filled_dates']}\n"
    )
    for name in tool.RISK_FILES:
        (risk / name).write_text(line, encoding="utf-8")
    walks.sums(risk, tool.RISK_FILES)
    # Two list dates are too few for a block: a fixed one keeps the table going.
    real = tool.ra.interval
    monkeypatch.setattr(
        tool.ra, "interval", lambda v, size, *a: {**real(v, 1, *a), "block": size}
    )
    return common


def write(folder, issue, name, value):
    (folder / issue / name).write_text(json.dumps(value), encoding="utf-8")
    walks.sums(folder / issue, [name])


def go(args, out, *extra):
    return walks.command(tool, [*args, *extra, "--out", str(out)])


def files(out):
    return {
        str(p.relative_to(out)): p.read_bytes()
        for p in sorted(out.rglob("*"))
        if p.is_file() and p.name != "timings.json" and "raw" not in p.parts
    }


def test_the_run_twice_writes_the_same_bytes(args, tmp_path):
    before = hashlib.sha256(Path(args[1]).read_bytes()).hexdigest()
    outs = [tmp_path / "a", tmp_path / "b"]
    for out in outs:
        assert go(args, out) == 0
    assert files(outs[0]) == files(outs[1])
    assert set(files(outs[0])) == {
        "check.json", "daily.csv", "summary.md", "tables.json", "trades.csv",
    }  # fmt: skip
    assert hashlib.sha256(Path(args[1]).read_bytes()).hexdigest() == before
    tables = json.loads((outs[0] / "tables.json").read_text("utf-8"))
    assert set(tables["segments"]) == set(tool.SEGMENTS)
    text = (outs[0] / "summary.md").read_text("utf-8")
    assert f"**{tool.LABEL}。**" in text and tool.PLACES[tables["place"]] in text
    for part in (*tool.NOTES, *tool.POINTS.values()):
        assert part in text
    assert go(args, outs[0]) == 3  # not empty


def test_the_check_trades_no_capped_list_and_writes_no_return(
    args, tmp_path, monkeypatch
):
    asked, real = [], tool.trade
    monkeypatch.setattr(tool, "trade", lambda *a: asked.append(a[2]) or real(*a))
    assert go(args, tmp_path / "a", "--check") == 0
    assert set(asked) == {"now"}
    assert set(files(tmp_path / "a")) == {"check.json"}
    text = (tmp_path / "a" / "check.json").read_text("utf-8")
    segments = json.loads(text)["segments"]
    for block in segments.values():
        assert set(block) <= {
            "lists", "against_1314", "against_1697", "against_1993", "replaced",
        }  # fmt: skip
        assert all(isinstance(key, str) for key in block["against_1697"])


@pytest.mark.parametrize(
    "path",
    [
        ("top5", "all", "max_drawdown"),
        ("top5", "all", "expectancy"),
        ("top5", "fills", "bought"),
        ("pool", "all", "return"),
    ],
)
def test_a_cell_unlike_1697_s_stops_before_a_capped_list(
    path, args, tmp_path, capsys, monkeypatch
):
    folder = Path(args[-1])
    grid = json.loads((folder / "1697" / tool.GRID_FILE).read_text("utf-8"))
    # The last segment loaded: the first is as published.
    cell = grid["segments"]["used"]["pools"]["candidate_pool"]["20"]
    cell[path[0]][path[1]][path[2]] += 1 if path[1] == "fills" else 1e-6
    write(folder, "1697", tool.GRID_FILE, grid)
    asked, real = [], tool.trade
    monkeypatch.setattr(tool, "trade", lambda *a: asked.append(a[2]) or real(*a))
    assert go(args, tmp_path / "a") == 3
    assert "#1697's" in capsys.readouterr().out
    assert set(asked) == {"now"} and files(tmp_path / "a") == {}


def test_other_evidence_unlike_the_run_stops_it(args, tmp_path, capsys):
    folder = Path(args[-1])
    path = folder / "1993" / tool.WINDOWS_FILE
    tables = json.loads(path.read_text("utf-8"))
    tables["zones"]["TZW"]["windows"][0]["max_drawdown"] -= 1e-6
    path.write_text(json.dumps(tables), encoding="utf-8")
    assert go(args, tmp_path / "a") == 3
    assert "SHA256SUMS" in capsys.readouterr().out
    walks.sums(folder / "1993", [tool.WINDOWS_FILE])
    assert go(args, tmp_path / "b") == 3
    assert "#1993's window 1 max_drawdown" in capsys.readouterr().out
    risk = folder / tool.RISK / "single-used.txt"
    risk.write_text("換掉的名額 1.0%", encoding="utf-8")
    walks.sums(folder / tool.RISK, tool.RISK_FILES)
    assert go(args, tmp_path / "c") == 3
    assert "not single.py's" in capsys.readouterr().out
    assert files(tmp_path / "c") == {}


def test_nothing_outside_the_segment_is_read(args, tmp_path):
    """Bars and the index before the first list date and after the last session
    change no output but the copy's own latest date."""

    assert go(args, tmp_path / "a") == 0
    first, last = tool.SPANS["used"]
    con = sqlite3.connect(args[1])
    prices = "open = open * 3, high = high * 3, low = low * 3, close = close * 3"
    con.execute(
        f"update market_bars set {prices} where trading_date < ?", (first.isoformat(),)
    )
    fields = [r[1] for r in con.execute("pragma table_info(market_bars)")]
    kept = [f for f in fields if f not in ("id", "trading_date")]
    values = [f"{f} * 3" if f in ("open", "high", "low", "close") else f for f in kept]
    con.execute(
        f"insert into market_bars (trading_date, {', '.join(kept)}) "
        f"select ?, {', '.join(values)} from market_bars where trading_date = ?",
        ((last + timedelta(days=1)).isoformat(), last.isoformat()),
    )
    con.commit()
    con.close()
    assert go(args, tmp_path / "b") == 0
    a, b = files(tmp_path / "a"), files(tmp_path / "b")
    for name in ("daily.csv", "trades.csv"):
        assert a[name] == b[name]
    tables = [json.loads(x["tables.json"]) for x in (a, b)]
    latest = [t["source"].pop("latest") for t in tables]
    assert latest[1] > latest[0] and tables[0] == tables[1]
    with (tmp_path / "a" / "daily.csv").open(encoding="utf-8", newline="") as handle:
        days = {row["date"] for row in csv.DictReader(handle)}
    assert min(days) > first.isoformat() and max(days) <= last.isoformat()


def test_the_definitions_are_pinned():
    assert tool.definitions_sha256() == DEFINITIONS_SHA256
