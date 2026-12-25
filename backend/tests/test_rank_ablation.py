"""rank_ablation (#1905): the product's rank reproduced, one part taken out
without touching the members, the conclusions and the same batch held 5, 10
and 20 sessions."""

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

from app import candidate_pool as cp
from app import short_pool as sp

_BASE = Path(__file__).resolve().parent / "test_momentum_gap.py"
_spec = importlib.util.spec_from_file_location("_ablation_base", _BASE)
gap = importlib.util.module_from_spec(_spec)
sys.modules["_ablation_base"] = gap
_spec.loader.exec_module(gap)
base, copy_db, allowed, inputs = gap.base, gap.copy_db, gap.allowed, gap.inputs
mb, bb, pr, mg = gap.mb, gap.bb, gap.pr, gap.tool
tool = base._tool("rank_ablation")

DEFINITIONS_SHA256 = "865af99b4d1e3128b88f4f8b7b59db3489598bddef3a3c34ff1072ecc3b416b7"
DAY = base.DAY
TIERS = {"short_pool": sp.SHORT_SOURCE_TIERS, "candidate_pool": cp.SOURCE_TIERS}


# --- the ranks ---------------------------------------------------------------------------


def entries(pool, rng, count=60):
    out = []
    for name in rng.sample(range(1, 500), count):
        entry = cp.Entry(name, tiers=TIERS[pool])
        kept = tool.SOURCES[pool]
        for source in rng.sample(kept, rng.randint(1, len(kept))):
            entry.add(cp.Hit(source, {}, DAY, [], order=rng.randint(1, 30)))
        # Few values, so there are exact ties, and some without a move.
        entry.features = {"return_5d": rng.choice([None, -0.1, 0.1, 0.05, 0.0, -0.2])}
        out.append(entry)
    return out


@pytest.mark.parametrize("pool", tool.MAIN)
def test_the_rank_with_nothing_taken_out_is_the_product_s(pool):
    rng = random.Random(5)
    for _ in range(20):
        ranked = cp.select_entries(entries(pool, rng), 40, 4)
        rows = tool.rows_of(ranked, pool)
        names = [e.instrument_id for e in ranked if e.selected]
        assert len(names) == 40
        shuffled = rng.sample(rows, len(rows))
        assert tool.reorder(shuffled, DAY, None) == names


@pytest.mark.parametrize("pool", tool.MAIN)
def test_an_ablation_changes_the_order_never_the_members(pool):
    rng = random.Random(6)
    rows = tool.rows_of(cp.select_entries(entries(pool, rng), 40, 4), pool)
    whole = tool.reorder(rows, DAY, None)
    assert len(tool.ablations(pool)) == {"short_pool": 4, "candidate_pool": 8}[pool]
    for drop in tool.ablations(pool):
        mine = tool.reorder(rows, DAY, drop)
        assert sorted(mine) == sorted(whole) and mine != whole


def test_a_source_taken_out_no_longer_counts():
    rows = [
        (1, ("breakout20", "volume_up"), 0.01),
        (2, ("breakout20",), -0.30),
        (3, ("volume_up",), 0.20),
        (4, ("chips_top20",), None),
    ]
    assert tool.reorder(rows, DAY, None) == [1, 2, 3, 4]
    # 1 falls back to one source and the smallest move; 3 has none left.
    assert tool.reorder(rows, DAY, "volume_up") == [2, 1, 4, 3]
    assert tool.reorder(rows, DAY, "breakout20") == [3, 1, 4, 2]


def test_without_the_move_a_tie_has_no_order_of_its_own():
    rows = [(n, ("volume_up",), n / 100) for n in range(1, 11)]
    rows.append((99, ("volume_up", "breakout20"), 0.0))
    seen = Counter()
    for k in range(400):
        order = tool.reorder(rows, DAY + timedelta(days=k), tool.MOVE, k % tool.DRAWS)
        assert order[0] == 99  # more sources still first
        seen.update(order[1:5])
    assert set(seen) == set(range(1, 11))  # 160 each expected, id and move aside
    assert all(110 < count < 210 for count in seen.values())
    one = tool.reorder(rows, DAY, tool.MOVE, 3)
    changed = [(n, s, -5.0 * n) for n, s, _ in rows]
    assert tool.reorder(changed, DAY, tool.MOVE, 3) == one


def test_nothing_after_t_moves_t_s_ranks():
    def ranks(change):
        panel = base.base.build_panel()
        days = list(panel.sessions)
        at = len(days) - 2
        # build_panel's signals are on its last bar: give T some of its own.
        for bar in range(at - 4, at + 1):
            panel.series[4].chips["foreign_buy"][bar] = 400_000.0
        panel.series[1].close[at], panel.series[1].volume[at] = 104.0, 18e6
        if change:
            for item in panel.series.values():
                for later in range(at + 1, len(item.dates)):
                    item.close[later] = item.open[later] = item.high[later] = 999.0
                    item.volume[later] = 9e9
        day = bb.rebuild_day(panel, days, at, None)
        return [tool.rows_of(getattr(day, bb._attr(pool)), pool) for pool in tool.MAIN]

    assert all(ranks(False)) and ranks(True) == ranks(False)


def test_a_source_the_rebuild_does_not_have_is_refused():
    entry = cp.Entry(1, selected=True, features={"return_5d": 0.1})
    entry.add(cp.Hit("hot_theme", {}, DAY, []))
    with pytest.raises(tool.AblationError):
        tool.rows_of([entry], "candidate_pool")


def test_the_overlap_counts_names_not_places():
    def day(moves):
        return [[n, ["volume_up"], m] for n, m in enumerate(moves, start=1)]

    rows = day([0.9, 0.8, 0.7, 0.6, 0.5, 0.4])
    rows[0][1] = ["breakout20", "volume_up"]
    rows[5][1] = ["chips_top20"]
    got = tool.overlap_block([["2025-03-03", rows, []]], "short_pool")
    parts = got["ablations"]
    assert parts["breakout20"]["overlap"] == 1.0  # 1 stays first by its move
    assert parts["breakout20"]["days_order_changed"] == 0.0
    # Without volume_up: 1 and 6 have a source left, then 2, 3, 4.
    assert parts["volume_up"]["overlap"] == pytest.approx(4 / 5)
    assert parts["volume_up"]["share_of_top"] == 1.0
    assert parts["volume_up"]["share_of_pool"] == pytest.approx(5 / 6)
    assert got["cut_inside_a_count"] == 1 and got["tied_at_the_cut"] == 5


def test_a_top_5_that_stays_has_no_return_computed():
    def found(value):
        parts = {drop: {"overlap": 0.5} for drop in tool.ablations("short_pool")}
        parts["breakout20"]["overlap"] = value
        return {"explore": {"short_pool": {"ablations": parts}}}

    assert "breakout20" not in tool.judged(found(tool.SAME_TOP), "short_pool")
    assert "breakout20" in tool.judged(found(tool.SAME_TOP - 0.001), "short_pool")


# --- the conclusions -----------------------------------------------------------------------


def test_the_family_s_interval_is_wider_on_the_same_error():
    rng = random.Random(2)
    values = [rng.gauss(0, 0.01) for _ in range(400)]
    one, many = (tool.interval(values, 20, 0.0005, m) for m in (1, 12))
    plain = mg.interval(values, 20, 0.0005)
    assert {k: many[k] for k in plain} == plain
    assert one["joint_low"] == pytest.approx(plain["low"])
    assert one["joint_days_needed"] == plain["days_needed"]
    # t(1 - 0.05/24, 19) = 3.2550 (Bonferroni over 12, two-sided)
    assert many["mean"] - many["joint_low"] == pytest.approx(
        3.2550 * many["error"], rel=1e-3
    )
    assert many["joint_days_needed"] > plain["days_needed"]


def both(mean, half, joint):
    one = {"mean": mean, "low": mean - half, "high": mean + half,
           "joint_low": mean - joint, "joint_high": mean + joint}  # fmt: skip
    return {"main": one, "wide": one}


def test_the_conclusions():
    flat = both(0.1, 5.0, 9.0)
    assert tool.conclude(both(1.5, 0.9, 1.4), flat, 1.0) == "carries"
    assert tool.conclude(both(-1.5, 0.9, 1.4), both(-0.1, 5, 9), 1.0) == "drags"
    # Told apart alone, not over the family.
    assert tool.conclude(both(1.5, 0.9, 1.6), flat, 1.0) == "unclear"
    assert tool.conclude(both(1.5, 0.9, 1.4), both(-0.1, 5, 9), 1.0) == "unclear"
    assert tool.conclude(both(0.9, 0.3, 0.5), flat, 1.0) == "unclear"
    assert tool.conclude(both(0.3, 0.5, 0.6), flat, 1.0) == "small"
    # Inside the bounds alone, not over the family (決定 8073919854).
    assert tool.conclude(both(0.3, 0.5, 0.7), flat, 1.0) == "unclear"
    # The used segment's veto is the family's too.
    assert tool.conclude(both(0.3, 0.5, 0.6), both(2, 1, 1.5), 1.0) == "unclear"
    assert tool.conclude(both(0.3, 0.5, 0.6), both(2, 1, 2.5), 1.0) == "small"


# --- the same batch ------------------------------------------------------------------------------


def batch(market, rng, sessions):
    days = [
        bb.Day(market.panel.sessions[s],
               [bb.Pick(n, r, ()) for r, n in enumerate(rng.sample(range(1, 10), 7))],
               [], {}, "")
        for s in range(sessions)
    ]  # fmt: skip
    end = len(market.panel.sessions) - 1
    return days, end


def test_the_three_holds_share_every_buy():
    market, rng = base.walk()
    panel = market.panel
    panel.index_close.update({d: 1000.0 + k for k, d in enumerate(panel.sessions)})
    days, end = batch(market, rng, 60)
    quote = bb.exit_quote(market, {})
    got, rows = tool.batch_of(market, days, {}, end, quote)
    assert got["list_dates"] == end - 20 + 1 == 50
    five, ten, twenty = (got["holds"][k] for k in ("5", "10", "20"))
    for block in (five, ten, twenty):
        assert block["bought"] == len(rows) == block["every"]["trades"]
        assert block["due"] == 250 == block["bought"] + block["limit_up"]
        assert block["every"]["expectancy"] == pytest.approx(
            statistics.fmean(
                r[2 + (block is not five) + (block is twenty)] for r in rows
            )
        )
    assert five["limit_up"] and five["apart"]["trades"] == twenty["apart"]["trades"]
    assert five["apart"]["trades"] < five["every"]["trades"]
    assert (five["not_due"], twenty["not_due"]) == (0, 10)
    assert (five["left_out_for_the_batch"], twenty["left_out_for_the_batch"]) == (10, 0)
    # Before costs, from the engine without them; the parts add up.
    picks = {s + 1: bb.selected_ids(days[s].short) for s in range(50)}
    means = {}
    for hold, block in ((5, five), (10, ten), (20, twenty)):
        with mb.costless():
            done = pr.simulate(picks, quote, 1, end, hold, 5)
            means[hold] = statistics.fmean(
                tool.valued(p, Counter()) for p in done.positions
            )
        parts = block["per_session"]
        assert parts["gross"] == pytest.approx(means[hold] / hold)
        assert parts["gross"] - parts["cost"] == pytest.approx(parts["net"])
        assert parts["cost"] == pytest.approx(0.00685 / hold, rel=0.1)
    for found in got["per_session_less_5"].values():
        gross, cost, net = (
            found[name]["main"]["mean"] for name in ("gross", "cost", "net")
        )
        assert gross + cost == pytest.approx(net) and cost > 0
        assert (
            found["net"]["main"]["block"] == 40 and found["net"]["wide"]["block"] == 60
        )
    # One trade by hand: T+1's open to the K-th close, a round trip off.
    by_day = {d: k for k, d in enumerate(panel.sessions)}
    checked = 0
    for day, name, *values in rows:
        at = next(k for d, k in by_day.items() if d.isoformat() == day)
        item = panel.series[name]
        for hold, value in zip(tool.HOLDS, values):
            q = quote(name, at + hold)
            if q.locked_down:
                continue
            gross = item.close[at + hold] / item.open[at + 1]
            assert 1 + value == pytest.approx(gross * mb.cost_factor())
            checked += 1
    assert checked > 500


def test_a_sale_locked_to_the_end_is_valued_not_left_out():
    held = pr.Position(0, 1, 10.0, 1, 5, 1000.0, 90.0, None, None, "unsold")
    counts = Counter()
    value = tool.valued(held, counts)
    assert value == pytest.approx(10 * 90 * 0.9995 * (1 - 0.004425) / 1000 - 1)
    assert counts["valued_at_the_end"] == 1


def test_a_name_is_counted_again_only_after_the_longest_hold():
    keys = [(1, 7), (1, 8), (5, 7), (20, 7), (21, 7), (40, 7), (41, 7)]
    assert tool.apart(keys, 20) == [True, True, False, False, True, False, True]


# --- the command on #1604's fixture -----------------------------------------------------------------


HELD = ("5", "10")
CELLS = [f"used-short_pool-K{hold}" for hold in HELD]


@pytest.fixture
def ablation_args(inputs, tmp_path):
    """#1697, #1842, #1875 and #1896's own outputs on the fixture, two cells."""

    held = [*(part for hold in HELD for part in ("--hold", hold))]
    lists = inputs[inputs.index("--lists") + 1]
    shared = [*inputs, "--pool", "short_pool", *held]
    for module, issue, files in (
        (mb, "1875", ["run1/momentum/used.json", *(f"run1/cells/{c}.json" for c in CELLS)]),
        (mg, "1896", [f"run1/daily/{c}.csv" for c in CELLS]),
    ):  # fmt: skip
        out = tmp_path / issue
        assert base.command(module, [*shared, "--out", str(out / "run1")]) == 0
        base.sums(out, files)
        shared[shared.index("--evidence") + 1] = str(tmp_path / "1875")
    shared[shared.index("--evidence") + 1] = str(tmp_path)
    assert lists == str(tmp_path / "1842")
    return shared


def test_one_process_or_three_write_the_same_bytes(
    ablation_args, tmp_path, monkeypatch
):
    monkeypatch.setattr(tool, "CHUNK", 3)
    forked, real = [], tool.multiprocessing.get_context

    def recorded(method):
        forked.append(method)
        return real(method)

    monkeypatch.setattr(tool.multiprocessing, "get_context", recorded)
    outs = [tmp_path / "a", tmp_path / "b"]
    for out, jobs in zip(outs, ("1", "3")):
        args = [*ablation_args, "--jobs", jobs, "--out", str(out)]
        assert base.command(tool, args) == 0
        assert len(forked) == (0 if jobs == "1" else 2)  # the ranks, the cells
    written = sorted(
        p.relative_to(outs[0]) for p in outs[0].rglob("*")
        if p.is_file() and p.name != "timings.json" and "raw" not in p.parts
    )  # fmt: skip
    assert {str(p) for p in written} == {
        "overlap.json", "ranks/used.json", "batch/used.json", "batch/used.csv",
        *(f"cells/{c}.json" for c in CELLS), *(f"daily/{c}.csv" for c in CELLS),
    }  # fmt: skip
    for name in written:
        assert (outs[0] / name).read_bytes() == (outs[1] / name).read_bytes()
    cell = json.loads((outs[0] / "cells/used-short_pool-K5.json").read_text("utf-8"))
    with (outs[0] / "daily/used-short_pool-K5.csv").open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    for drop, block in cell["ablations"].items():
        gaps = [float(r["list_net"]) - float(r[f"{drop}_net"]) for r in rows]
        assert block["net"]["main"]["mean"] == statistics.fmean(gaps)
    assert set(cell["ablations"]) == set(tool.ablations("short_pool"))
    assert base.command(tool, [*ablation_args, "--out", str(outs[0])]) == 3


@pytest.mark.parametrize("which", ["1697", "1842", "1875", "1896"])
def test_a_baseline_unlike_the_earlier_ones_stops_the_run(
    which, ablation_args, tmp_path
):
    folder = tmp_path / which
    if which == "1896":
        name = "run1/daily/used-short_pool-K5.csv"
        lines = (folder / name).read_text("utf-8").splitlines()
        cells = lines[-1].split(",")
        cells[lines[0].split(",").index("list_net")] = "0.5"
        text = "\n".join([*lines[:-1], ",".join(cells)]) + "\n"
        names = [f"run1/daily/{c}.csv" for c in CELLS]
    elif which == "1842":
        name = "run1/lists/used.json"
        stored = json.loads((folder / name).read_text("utf-8"))
        stored["days"][-1][1] = [*stored["days"][-1][1], 2]
        text, names = (
            json.dumps(stored),
            [f"run1/lists/{s}.json" for s in tool.SEGMENTS],
        )
    elif which == "1875":
        name = "run1/cells/used-short_pool-K5.json"
        stored = json.loads((folder / name).read_text("utf-8"))
        stored["methods"]["pool"]["net"]["return"] += 1e-12
        text = json.dumps(stored)
        names = [f"run1/cells/{c}.json" for c in CELLS]
    else:
        name = "run/tables.json"
        stored = json.loads((folder / name).read_text("utf-8"))
        cell = stored["segments"]["used"]["pools"]["short_pool"]["5"]
        cell["top5"]["all"]["return"] += 1e-12
        text, names = json.dumps(stored), list(mb.hp.INPUTS)
    (folder / name).write_text(text, encoding="utf-8")
    out = tmp_path / "out"
    assert base.command(tool, [*ablation_args, "--out", str(out)]) == 3  # its sha256
    base.sums(folder, names)
    assert base.command(tool, [*ablation_args, "--out", str(out)]) == 3
    assert not (out / "cells").exists()


def test_the_first_step_alone_computes_no_return(ablation_args, tmp_path, monkeypatch):
    def refused(*args, **kwargs):
        raise AssertionError("a return was computed")

    monkeypatch.setattr(tool.pr, "simulate", refused)
    out = tmp_path / "ranks"
    args = list(ablation_args)
    at = args.index("--evidence")
    del args[at : at + 2]
    assert base.command(tool, [*args, "--ranks", "--out", str(out)]) == 0
    assert (out / "overlap.json").exists() and not (out / "cells").exists()


def test_the_report_of_every_cell(ablation_args, tmp_path):
    out = tmp_path / "out"
    assert base.command(tool, [*ablation_args, "--out", str(out)]) == 0
    one = json.loads((out / "cells/used-short_pool-K5.json").read_text("utf-8"))
    found = json.loads((out / "overlap.json").read_text("utf-8"))["used"]
    batches = json.loads((out / "batch/used.json").read_text("utf-8"))
    long = [random.Random(k).gauss(0, 0.01) for k in range(400)]
    cells = {}
    for s in tool.SEGMENTS:
        for p in tool.MAIN:
            for k in tool.HOLDS:
                judged = tool.intervals(long, k, mg.MEANINGFUL / k, 12)
                block = {
                    **one["ablations"]["volume_up"],
                    "net": judged,
                    "ideal": judged,
                }
                cells[s, p, k] = {
                    **one, "segment": s, "pool": p, "hold": k, "family": 12,
                    "bound": mg.MEANINGFUL / k,
                    "rank": {"net": judged, "ideal": judged},
                    "ablations": {d: block for d in tool.ablations(p)},
                }  # fmt: skip
    chosen = {p: tool.ablations(p) for p in tool.MAIN}
    chosen["candidate_pool"] = chosen["candidate_pool"][1:]
    overlaps = {s: found for s in tool.SEGMENTS}
    tool.write_report(
        out, cells, {s: batches for s in tool.SEGMENTS}, overlaps, chosen, one["source"]
    )
    text = (out / "summary.md").read_text("utf-8")
    for note in (tool.LABEL, *tool.NOTES):
        assert note in text
    rows = json.loads((out / "verdict.json").read_text("utf-8"))["ablations"]
    assert len(rows) == 12
    assert [r["drop"] for r in rows if r["result"] == "same_top"] == ["mops_event"]
    assert tool.RESULTS["same_top"] in text and "同一批：排除幾筆" in text


def test_the_processes_keep_the_order_and_their_errors():
    def work(at):
        if at == 9:
            raise tool.AblationError("the ninth")
        return at * at

    assert list(tool.spread(work, 9, 3)) == [at * at for at in range(9)]
    with pytest.raises(tool.AblationError, match="the ninth"):
        list(tool.spread(work, 10, 3))


def test_the_definitions_are_the_ones_fixed_before_the_run():
    assert tool.definitions_sha256() == DEFINITIONS_SHA256


def test_no_option_for_the_unread_segments():
    for segment in ("validation", "reserve"):
        with pytest.raises(SystemExit):
            tool._parser().parse_args(
                ["--db", "x", "--out", "x", "--lists", "x", "--segment", segment]
            )
