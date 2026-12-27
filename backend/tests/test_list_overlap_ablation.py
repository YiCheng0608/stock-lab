"""list_overlap_ablation (#1937): the traits are the list's as it is, a cut only
moves the same pool's next ranks up, each trait's part adds up to the
published gap, and #1905 is reproduced before a cut is traded."""

from __future__ import annotations

import csv
import importlib.util
import json
import random
import statistics
import sys
from pathlib import Path

import pytest

_BASE = Path(__file__).resolve().parent / "test_rank_ablation.py"
_spec = importlib.util.spec_from_file_location("_overlap_base", _BASE)
ablation = importlib.util.module_from_spec(_spec)
sys.modules["_overlap_base"] = ablation
_spec.loader.exec_module(ablation)
base, copy_db, allowed, inputs = (
    ablation.base, ablation.copy_db, ablation.allowed, ablation.inputs
)  # fmt: skip
ablation_args = ablation.ablation_args
bb, pr, mb, mg, ra = ablation.bb, ablation.pr, ablation.mb, ablation.mg, ablation.tool
tool = base._tool("list_overlap_ablation")

DEFINITIONS_SHA256 = "992f561a307764b97c72a1b4777d4d0519cbc965310d5dc9d28a0a4cfa767ec0"

# Three list dates.  Date 2's top 5 keeps 1 and 2 of date 1's; 6 was only
# sixth, 7 is in the candidate top 5 of date 2, 9 in that of date 1 alone.
ROWS = [
    ["2025-03-03", [1, 2, 3, 4, 5, 6, 7, 8], [9, 3, 20, 21, 22, 1]],
    ["2025-03-04", [1, 6, 2, 9, 7, 8, 5, 10, 11, 12], [7, 2, 30, 31, 32, 1]],
    ["2025-03-05", [6, 8, 12, 13, 14, 1, 7], [40, 41, 42, 43, 44, 6]],
]


# --- the traits and the cuts -----------------------------------------------------------


def test_a_repeat_is_of_the_list_as_it_is_and_the_first_date_is_unknown():
    first, second, third = tool.traits_of(ROWS)
    assert first["repeat"] is None
    assert second["repeat"] == {1, 2, 3, 4, 5}
    # As it is: 1, 2 and 7, which the cuts took out the day before, count; 8,
    # which only the cuts' lists held then, does not.
    assert third["repeat"] == {1, 6, 2, 9, 7}
    assert tool.label(1, first) == (None, False)
    assert tool.label(1, second) == (True, False)
    assert tool.label(6, second) == (False, False)  # sixth, not in the top 5


def test_a_shared_name_is_of_the_same_date_s_candidate_top_5():
    first, second, third = tool.traits_of(ROWS)
    assert first["dual"] == {9, 3, 20, 21, 22}  # 1 is sixth there
    assert second["dual"] == {7, 2, 30, 31, 32}  # 9 was the day before
    assert tool.label(2, second) == (True, True)
    assert tool.label(9, second) == (False, False)
    assert tool.label(6, third) == (True, False)


def test_a_cut_moves_the_same_pool_s_next_ranks_up():
    first, second, _ = tool.traits_of(ROWS)
    # Unknown: the first list date stays as it is.
    assert tool.without(ROWS[0][1], first["repeat"]) == ROWS[0][1]
    # 5 is ninth-hand: in the top 5 the date before, so it does not move up.
    assert tool.without(ROWS[1][1], second["repeat"]) == [6, 9, 7, 8, 10, 11, 12]
    assert tool.without(ROWS[1][1], second["dual"]) == [1, 6, 9, 8, 5, 10, 11, 12]
    for cut in tool.CUTS:
        left = tool.without(ROWS[1][1], second[cut])
        assert left == [n for n in ROWS[1][1] if n in left]  # the pool's order


def test_the_inventory_by_hand():
    found = tool.inventory(ROWS)
    assert (found["list_dates"], found["places"], found["unknown_places"]) == (3, 15, 5)
    # Date 2: 1 repeat, 2 both, 7 dual, 6 and 9 neither.  Date 3: 6 repeat.
    assert (found["repeat_and_dual"], found["repeat_only"]) == (1, 2)
    assert (found["dual_only"], found["neither"]) == (1, 6)
    assert found["renewed"] == pytest.approx(3 / 10)
    repeat, dual = found["cuts"]["repeat"], found["cuts"]["dual"]
    assert (repeat["in_top"], repeat["known_places"]) == (3, 10)
    assert repeat["dates_by_taken"] == [0, 1, 1, 0, 0, 0]
    assert repeat["overlap"] == pytest.approx((1 + 3 / 5 + 4 / 5) / 3)
    assert repeat["dates_under_top"] == 1  # date 3 has 8, 12, 13, 14 left
    # 8 (sixth) and 10 (eighth) move up on date 2, nobody can on date 3.
    assert repeat["median_rank_moved_up"] == 7 and repeat["deepest_rank_moved_up"] == 8
    # Only the top 5's carriers gone: 5 on date 2, 1 on date 3.
    assert repeat["carriers_below_the_top"] == 2
    assert (repeat["in_pool"], repeat["known_pool"]) == (6, 17)
    # The first date's shared name is known: 3.
    assert (dual["in_top"], dual["known_places"]) == (3, 15)
    assert dual["dates_by_taken"] == [1, 1, 1, 0, 0, 0]
    assert dual["dates_under_top"] == 0


def test_a_name_twice_is_refused():
    with pytest.raises(tool.OverlapError, match="twice"):
        tool.traits_of([["2025-03-03", [1, 1], []]])


# --- the portfolios ------------------------------------------------------------------------


def walked(sessions=60, seed=7):
    market, rng = base.walk(seed=seed, stocks=14)
    panel = market.panel
    panel.index_close.update({d: 1000.0 + k for k, d in enumerate(panel.sessions)})
    rows = [
        [
            panel.sessions[s].isoformat(),
            rng.sample(range(1, 15), 12),
            rng.sample(range(1, 15), 12),
        ]
        for s in range(sessions)
    ]
    return market, rows, len(panel.sessions) - 1, bb.exit_quote(market, {})


def direct(names, quote, first, last, hold, top):
    picks = {s + 1: found for s, found in enumerate(names)}
    return pr.daily_returns(pr.simulate(picks, quote, first, last, hold, top).equity)


def expected_of(market, rows, quote, last, hold):
    names = [row[1] for row in rows]
    return {
        "date": [d.isoformat() for d in market.panel.sessions[1 : last + 1]],
        "list_net": direct(names, quote, 1, last, hold, 5),
        "pool_net": direct(names, quote, 1, last, hold, None),
    }


def test_a_cell_is_the_engine_on_the_cut_lists():
    market, rows, end, quote = walked()
    hold, last = 5, 59 + 5
    expected = expected_of(market, rows, quote, last, hold)
    cell, series, dates = tool.cell_of(
        market.panel, rows, {}, end, quote, hold, expected
    )
    assert cell["list_dates"] == 60 and len(dates) == last
    # Written out here again, not with the tool's own functions.
    left = {"repeat": [], "dual": []}
    for at, (_, short, candidate) in enumerate(rows):
        gone = rows[at - 1][1][:5] if at else []
        left["repeat"].append([n for n in short if n not in gone])
        left["dual"].append([n for n in short if n not in candidate[:5]])
    for cut, names in left.items():
        net = direct(names, quote, 1, last, hold, 5)
        assert series[f"{cut}_net"] == net != series["list_net"]
        gaps = [a - b for a, b in zip(series["list_net"], net)]
        block = cell["cuts"][cut]["net"]
        assert block["main"]["mean"] == statistics.fmean(gaps)
        assert block == ra.intervals(gaps, hold, 0.0034 / 5, 2)
        assert cell["lists"][cut]["bought"] <= 300
    # The unknown first date is bought as it is.
    assert series["repeat_net"][0] == series["list_net"][0]


def test_a_list_or_pool_unlike_1905_s_stops_before_a_cut(monkeypatch):
    market, rows, end, quote = walked()
    good = expected_of(market, rows, quote, 64, 5)
    runs, real = [], tool.curve

    def counted(*args):
        runs.append(args)
        return real(*args)

    monkeypatch.setattr(tool, "curve", counted)
    for name in ("list_net", "pool_net", "date"):
        bad = {k: list(v) for k, v in good.items()}
        bad[name][-1] = (
            "2000-01-01" if name == "date" else bad[name][-1] + 1e-16 + 1e-15
        )
        runs.clear()
        with pytest.raises(tool.OverlapError, match=f"{name} is not #1905's"):
            tool.cell_of(market.panel, rows, {}, end, quote, 5, bad)
        assert len(runs) == 2  # the list and its pool


def test_one_repeat_that_rises_is_worth_a_fifth_of_its_gain():
    """Two list dates, K = 1: on the second, 1 is a repeat that gains 5 %
    from open to close, and 6, which stands in for it, is flat."""

    def stock(name, closes):
        return base.series(name, closes, opens=[100.0] * 4)

    items = [stock(1, [100, 100, 105, 100])]
    items += [stock(n, [100.0] * 4) for n in range(2, 12)]
    market = base.market_of(items)
    quote = bb.exit_quote(market, {})
    days = [d.isoformat() for d in market.panel.sessions]
    rows = [[days[0], [1, 2, 3, 4, 5, 6], []], [days[1], [1, 7, 8, 9, 10, 6], []]]
    names = [row[1] for row in rows]
    expected = {
        "date": days[1:3],
        "list_net": direct(names, quote, 1, 2, 1, 5),
        "pool_net": direct(names, quote, 1, 2, 1, None),
    }
    cell, series, _ = tool.cell_of(market.panel, rows, {}, 3, quote, 1, expected)
    kept = 0.9995 * (1 - 0.004425) / (1.0005 * 1.001425)
    assert series["list_net"][1] == pytest.approx(0.2 * 1.05 * kept + 0.8 * kept - 1)
    assert series["repeat_net"][1] == pytest.approx(kept - 1)
    assert cell["cuts"]["repeat"]["net"]["main"]["mean"] == pytest.approx(
        0.01 * kept / 2
    )
    assert series["dual_net"] == series["list_net"]


def test_a_name_gone_before_the_buy_is_replaced_and_a_buy_without_cash_is_none():
    market, rows, end, quote = walked()
    name = rows[0][1][0]
    assert (
        bb.tradable_picks({1: rows[0][1]}, {name: (0, 1.0)}, tool.Counter())[1]
        == (rows[0][1][1:])
    )
    # One account whose only name can never be sold: the next buys have no cash.
    locked = pr.Quote(100.0, 100.0, True, False, True)
    stats = tool.curve({1: [1], 2: [1], 3: [1]}, lambda n, s: locked, 1, 3, 1, 1)[1]
    assert (stats["bought"], stats["no_cash"], stats["trades"]["trades"]) == (1, 2, 0)


# --- each trait's part of the gap -----------------------------------------------------------


def place(day, name, repeat, dual, net, pool, buys):
    holds = tool.HOLDS
    return [
        day,
        name,
        repeat,
        dual,
        dict.fromkeys(holds, net),
        dict.fromkeys(holds, pool),
        buys,
    ]


def test_the_parts_by_hand():
    # Date 1 (unknown) +1 % and −1 % over a pool of 0; date 2 four buys over
    # a pool of 1 %: excess +3, −2, +1, −1 %.
    places = [
        place("2025-03-03", 1, None, False, 0.01, 0.0, 2),
        place("2025-03-03", 3, None, True, -0.01, 0.0, 2),
        place("2025-03-04", 1, True, False, 0.04, 0.01, 4),
        place("2025-03-04", 2, True, True, -0.01, 0.01, 4),
        place("2025-03-04", 7, False, True, 0.02, 0.01, 4),
        place("2025-03-04", 6, False, False, 0.00, 0.01, 4),
    ]
    gap = statistics.fmean([0.0, statistics.fmean([0.04, -0.01, 0.02, 0.0]) - 0.01])
    found = tool.parts_of(places, 5, gap)
    part = {name: 100 * g["part"] for name, g in found["groups"].items()}
    assert part == pytest.approx(
        {
            "repeat": (3 - 2) / 4 / 2, "not_repeat": (1 - 1) / 4 / 2, "unknown": 0.0,
            "dual": (-1 / 2 + (-2 + 1) / 4) / 2, "not_dual": (1 / 2 + (3 - 1) / 4) / 2,
            "repeat_only": 3 / 8, "both": -2 / 8, "dual_only": 1 / 8, "neither": -1 / 8,
        },
        abs=1e-12,
    )  # fmt: skip
    for split in tool.SPLITS:
        assert sum(part[name] for name in split) == pytest.approx(100 * gap)
    assert found["groups"]["repeat"]["excess"] == pytest.approx(0.005)
    assert found["groups"]["repeat"]["trades"]["win_rate"] == 0.5
    with pytest.raises(tool.OverlapError, match="not #1905's"):
        tool.parts_of(places, 5, gap + 1e-15)


def test_every_buy_is_in_one_group_of_each_split():
    for repeat in (True, False, None):
        for dual in (True, False):
            for split in tool.SPLITS:
                assert sum(tool.GROUPS[g](repeat, dual) for g in split) == 1


def test_parts_that_do_not_add_up_stop_the_run(monkeypatch):
    monkeypatch.setattr(tool, "TOLERANCE", -1.0)
    with pytest.raises(tool.OverlapError, match="add up"):
        tool.parts_of([place("2025-03-04", 1, True, False, 0.1, 0.0, 1)], 5, 0.1)


def test_the_places_are_1905_s_same_batch():
    market, rows, end, quote = walked()
    days = [
        bb.Day(tool.date.fromisoformat(day),
               [bb.Pick(n, r, ()) for r, n in enumerate(short)], [], {}, "")
        for day, short, _ in rows
    ]  # fmt: skip
    batch, theirs = ra.batch_of(market, days, {}, end, quote)
    places = tool.places_of(market.panel, rows, {}, end, quote)
    stored = [[str(v) for v in row] for row in theirs]
    tool.same_batch(places, stored)
    for hold in tool.HOLDS:
        gap = batch["holds"][str(hold)]["less_pool"]["main"]["mean"]
        assert tool.parts_of(places, hold, gap)["gap"] == gap
    stored[0][2] = str(float(stored[0][2]) + 1e-15)
    with pytest.raises(tool.OverlapError, match="same batch"):
        tool.same_batch(places, stored)


# --- what a cut trades for what ---------------------------------------------------------------


def test_the_swaps_by_hand():
    """1 to 5 are listed on both dates but 5, which 6 follows on the second.
    There 1 (+5 %), 2 (−5 %), 3 and 4 are repeats, 4 locked at the limit; 7
    (+5 %), 8 (locked), 9 and 10 (flat) move up."""

    n = 24
    moves = {1: 105.0, 2: 95.0, 7: 105.0, 4: 110.0, 8: 110.0}

    def stock(name):
        after = moves.get(name, 100.0)
        # Bought on session 2 at 100 and held there after the move; the
        # limit-up ones open where they close.
        opens = [100.0] * 2 + [after if after == 110.0 else 100.0] + [after] * (n - 3)
        return base.series(name, [100.0] * 2 + [after] * (n - 2), opens=opens)

    market = base.market_of([stock(k) for k in range(1, 11)])
    days = [d.isoformat() for d in market.panel.sessions]
    rows = [
        [days[0], [1, 2, 3, 4, 5, 6], []],
        [days[1], [1, 2, 3, 4, 6, 7, 8, 5, 9, 10], []],
    ]
    quote = bb.exit_quote(market, {})
    assert quote(4, 2).locked_up and quote(8, 2).locked_up
    swaps = tool.swaps_of(market.panel, rows, {}, n - 1, quote)
    listed = {side: [x[3] for x in swaps if x[:2] == ["repeat", side]]
              for side in tool.SIDES}  # fmt: skip
    # 6 is on both; 5, a repeat below the top, does not move up.
    assert listed == {"out": [1, 2, 3, 4], "in": [7, 8, 9, 10]}
    assert {x[2] for x in swaps} == {days[1]}  # the unknown first date: nothing
    kept = 0.9995 * (1 - 0.004425) / (1.0005 * 1.001425)
    for hold in tool.HOLDS:
        found = tool.swap_block(swaps, hold)
        out, moved = found["repeat"]["out"], found["repeat"]["in"]
        assert (out["listed"], out["bought"], out["winners"]) == (4, 3, 1)
        assert (out["limit_up"], out["not_tradable"], out["no_cash"]) == (1, 0, 0)
        assert out["net"] == pytest.approx((1.05 + 0.95 + 1) / 3 * kept - 1)
        assert (moved["listed"], moved["bought"], moved["winners"]) == (4, 3, 1)
        assert moved["net"] == pytest.approx((1.05 + 1 + 1) / 3 * kept - 1)
        assert found["dual"]["out"]["listed"] == found["dual"]["in"]["listed"] == 0
        assert found["dual"]["in"]["net"] is None


def test_the_names_taken_out_are_the_same_batch_s_buys():
    market, rows, end, quote = walked()
    swaps = tool.swaps_of(market.panel, rows, {}, end, quote)
    places = tool.places_of(market.panel, rows, {}, end, quote)
    for cut, at in (("repeat", 2), ("dual", 3)):
        mine = {(x[2], x[3]): x[5] for x in swaps if x[:2] == [cut, "out"] and not x[4]}
        assert mine == {(p[0], p[1]): p[4] for p in places if p[at] is True}
        sides = [sum(x[:2] == [cut, side] for x in swaps) for side in tool.SIDES]
        assert sides[0] == sides[1] > 0  # nobody short of five


# --- the command on #1604's fixture ----------------------------------------------------------


@pytest.fixture
def three_holds(monkeypatch):
    held = tuple(map(str, tool.HOLDS))
    monkeypatch.setattr(ablation, "HELD", held)
    monkeypatch.setattr(ablation, "CELLS", [f"used-short_pool-K{k}" for k in held])
    # The fixture has the used segment only; the command has no such option.
    monkeypatch.setattr(tool, "SEGMENTS", ("used",))


@pytest.fixture
def overlap_args(three_holds, ablation_args, tmp_path):
    out = tmp_path / "1905"
    assert base.command(ra, [*ablation_args, "--out", str(out / "run1")]) == 0
    base.sums(out, tool.stored_names())
    keep = ("--db", "--min-free-gb", "--first", "--lists")
    return [
        *(
            part
            for flag, value in zip(ablation_args[::2], ablation_args[1::2])
            if flag in keep
            for part in (flag, value)
        ),
        "--evidence",
        str(out),
    ]


def written(out):
    return {
        str(p.relative_to(out)) for p in out.rglob("*")
        if p.is_file() and p.name != "timings.json" and "raw" not in p.parts
    }  # fmt: skip


def test_two_runs_write_the_same_bytes(overlap_args, tmp_path):
    outs = [tmp_path / "a", tmp_path / "b"]
    for out in outs:
        assert base.command(tool, [*overlap_args, "--out", str(out)]) == 0
    names = written(outs[0])
    assert names == {
        "inventory.json", "inventory.md", "parts/used.json", "parts/used.csv",
        "swaps/used.csv",
        *(f"{kind}/used-K{k}.{end}" for k in tool.HOLDS
          for kind, end in (("cells", "json"), ("daily", "csv"))),
    }  # fmt: skip
    for name in names:
        assert (outs[0] / name).read_bytes() == (outs[1] / name).read_bytes(), name
    # The files alone redo the differences and the parts.
    cell = json.loads((outs[0] / "cells/used-K5.json").read_text("utf-8"))
    with (outs[0] / "daily/used-K5.csv").open(encoding="utf-8") as handle:
        days = list(csv.DictReader(handle))
    for cut, block in cell["cuts"].items():
        gaps = [float(d["list_net"]) - float(d[f"{cut}_net"]) for d in days]
        assert block["net"]["main"]["mean"] == statistics.fmean(gaps)
    parts = json.loads((outs[0] / "parts/used.json").read_text("utf-8"))["holds"]["5"]
    with (outs[0] / "parts/used.csv").open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    repeats = [r for r in rows if r["repeat"] == "1"]
    assert parts["groups"]["repeat"]["buys"] == len(repeats)
    assert {r["list_date"] for r in rows if r["repeat"] == ""} == {rows[0]["list_date"]}
    mine = sum(
        (float(r["net_5"]) - float(r["pool_5"])) / int(r["buys"]) for r in repeats
    )
    assert parts["groups"]["repeat"]["part"] == pytest.approx(
        mine / parts["list_dates"]
    )
    assert base.command(tool, [*overlap_args, "--out", str(outs[0])]) == 3  # not empty


def test_the_inventory_reads_no_database_and_comes_first(
    overlap_args, tmp_path, monkeypatch
):
    out, order = tmp_path / "out", []
    real = tool.pr.simulate

    def watched(*args):
        order.append((out / "inventory.md").exists())
        return real(*args)

    monkeypatch.setattr(tool.pr, "simulate", watched)
    assert base.command(tool, [*overlap_args, "--out", str(out)]) == 0
    assert order and all(order)

    def refused(*_args, **_kwargs):
        raise AssertionError("more than the names was read")

    monkeypatch.setattr(tool.pr, "simulate", refused)
    monkeypatch.setattr(tool.ec, "load_market", refused)
    alone = tmp_path / "alone"
    lists = overlap_args[overlap_args.index("--lists") + 1]
    args = ["--inventory", "--lists", lists, "--out", str(alone)]
    assert base.command(tool, args) == 0
    assert written(alone) == {"inventory.json", "inventory.md"}
    assert (alone / "inventory.md").read_bytes() == (out / "inventory.md").read_bytes()


@pytest.mark.parametrize("which", ["lists", "daily", "batch", "gap"])
def test_an_input_unlike_its_evidence_stops_the_run(which, overlap_args, tmp_path):
    folder = tmp_path / ("1842" if which == "lists" else "1905")
    names = [
        line.split()[1] for line in (folder / "SHA256SUMS").read_text().splitlines()
    ]
    name = {
        "lists": "run1/lists/used.json",
        "daily": "run1/daily/used-short_pool-K5.csv",
        "batch": "run1/batch/used.csv",
        "gap": "run1/batch/used.json",
    }[which]
    path = folder / name
    text = path.read_text("utf-8")
    if which == "gap":
        found = json.loads(text)
        found["holds"]["5"]["less_pool"]["main"]["mean"] += 1e-12
        text = json.dumps(found)
    elif which == "lists":
        found = json.loads(text)
        found["days"][0][1].pop()
        text = json.dumps(found)
    else:
        lines = text.splitlines()
        row = lines[-1].split(",")
        at = lines[0].split(",").index("list_net" if which == "daily" else "net_5")
        row[at] = str(float(row[at]) + 1e-12)
        text = "\n".join([*lines[:-1], ",".join(row)]) + "\n"
    path.write_text(text, encoding="utf-8")
    out = tmp_path / "out"
    args = [*overlap_args, "--out", str(out)]
    assert base.command(tool, args) == 3 and not out.exists()  # its sha256
    base.sums(folder, names)
    assert base.command(tool, args) == 3
    assert not (out / "summary.md").exists() and not (out / "parts").exists()


def test_the_report(overlap_args, tmp_path, monkeypatch):
    out = tmp_path / "out"
    assert base.command(tool, [*overlap_args, "--out", str(out)]) == 0
    one = {k: json.loads((out / f"cells/used-K{k}.json").read_text("utf-8")) for k in tool.HOLDS}  # fmt: skip
    part = json.loads((out / "parts/used.json").read_text("utf-8"))["holds"]
    monkeypatch.setattr(tool, "SEGMENTS", ("explore", "used"))
    rng = random.Random(3)
    cells = {}
    for segment in tool.SEGMENTS:
        for hold in tool.HOLDS:
            cell = json.loads(json.dumps(one[hold])) | {"segment": segment}
            # 續榜 far below 0, 雙榜 next to it.
            for cut, mean in (("repeat", -0.01), ("dual", 0.0)):
                values = [mean + rng.gauss(0, 0.0005) for _ in range(400)]
                cell["cuts"][cut]["net"] = ra.intervals(values, hold, 0.0034 / hold, 2)
            cells[segment, hold] = cell
    source = one[5]["source"]
    tool.write_report(out, cells, {s: part for s in tool.SEGMENTS}, source)
    found = json.loads((out / "verdict.json").read_text("utf-8"))["cuts"]
    assert (found["repeat"]["result"], found["dual"]["result"]) == ("drags", "small")
    text = (out / "summary.md").read_text("utf-8")
    for said in (tool.LABEL, *tool.NOTES, *tool.GROUP_NAMES.values(), *tool.SIDE_NAMES.values(), "成交率",
                 ra.RESULTS["drags"], ra.RESULTS["small"]):  # fmt: skip
        assert said in text


def test_only_the_main_hold_of_both_segments_decides():
    def cell(result):
        mean, half = {"drags": (-0.01, 0.001), "small": (0.0, 0.0001)}[result]
        one = {"mean": mean, "joint_low": mean - half, "joint_high": mean + half,
               "days": 400, "joint_days_needed": 9}  # fmt: skip
        return {"cuts": {cut: {"net": {"main": one, "wide": one}} for cut in tool.CUTS}}

    cells = {
        (s, k): cell("drags" if k == 5 else "small")
        for s in ("explore", "used") for k in tool.HOLDS
    }  # fmt: skip
    assert tool.verdicts(cells)["dual"] == {"result": "drags", "days": 400, "days_needed": 9}  # fmt: skip


def test_the_definitions_are_the_ones_fixed_before_the_run():
    assert tool.definitions_sha256() == DEFINITIONS_SHA256
    assert (tool.MAIN, tool.TOP, tool.FAMILY, tool.POOL) == (5, 5, 2, "short_pool")


def test_no_option_for_a_segment_pool_or_hold():
    assert tool.SEGMENTS == ("explore", "used")
    for extra in ("--segment", "--pool", "--hold", "--cut"):
        with pytest.raises(SystemExit):
            tool._parser().parse_args(["--out", "x", "--lists", "x", extra, "5"])
    with pytest.raises(SystemExit):  # the whole run needs its evidence
        tool.main(["--out", "x", "--lists", "x"])
