"""tools/research/combined_judge.py: 第 2 版判定, 兩段合併 t (#1839).

docs/spec/evidence.md 新策略探索「判定」 and 「逐筆評估」.  Every trade test uses
the sum rule: a trade's daily parts add up to its net return.
"""

from __future__ import annotations

import ast
import math
import re
from datetime import date
from types import SimpleNamespace

import pytest
from test_trade_research import (  # noqa: F401
    ROOT,
    _tool,
    compressed,
    copy_of,
    days_,
    golden_db,
    one_process,
    tool,
)

ex, lib, pr = tool.ex, tool.lib, tool.ex.pr
cj = _tool("combined_judge")
MIN_T = ex.validation_min_t(116)
SIDE = {"days": 1227, "t": 2.5}


def excess(t, mean=None, days=1153):
    return {"days": days, "mean": t if mean is None else mean, "t": t}


def validated(numbers, absolute=0.001, days=1153, side=SIDE, hold=20, delisted=True):
    return cj.combined_judge(
        ex.VALIDATION, days, delisted, numbers, absolute, hold, side, MIN_T
    )


# --- the verdict (AC-1) ------------------------------------------------------------


def test_the_combined_t_is_the_registered_formula():
    assert cj.combined_t(900, 2.0, 1600, 3.0) == pytest.approx((60 + 120) / 50)
    assert cj.combined_t(900, None, 1600, 3.0) is None
    assert cj.combined_t(900, 2.0, 1600, None) is None


def test_the_combined_t_passes_just_above_the_threshold_only():
    n1, n2 = SIDE["days"], 1153
    exact = (MIN_T * math.sqrt(n1 + n2) - math.sqrt(n1) * SIDE["t"]) / math.sqrt(n2)
    assert 0 < exact < MIN_T  # 第 1 版 would not pass it
    assert validated(excess(exact + 1e-9)) == ex.PASSED
    assert validated(excess(exact - 1e-9)) == ex.FORWARD_WATCH


def test_a_negative_validation_is_reversed_whatever_the_combined_t():
    side = {"days": 3000, "t": 9.0}
    assert cj.combined_t(3000, 9.0, 1153, -0.5) > MIN_T
    assert validated(excess(-0.5), side=side) == ex.REVERSED


@pytest.mark.parametrize("absolute", [-0.0001, 0.0, None])
def test_an_absolute_return_not_above_zero_fails(absolute):
    assert validated(excess(5.0), absolute=absolute) == ex.VALIDATION_FAILED


def test_a_missing_t_or_a_zero_excess_fails():
    assert validated(excess(None, mean=0.001)) == ex.VALIDATION_FAILED
    assert validated(excess(None, mean=None)) == ex.VALIDATION_FAILED
    side = {"days": 3000, "t": 9.0}
    assert validated(excess(0.0), side=side) == ex.VALIDATION_FAILED


def test_too_few_days_or_no_delisted_stock_is_undecided():
    assert validated(excess(5.0, days=249), days=249) == ex.UNDECIDED
    assert validated(excess(5.0), delisted=False) == ex.UNDECIDED


@pytest.mark.parametrize("t", [None, -1.0, 1.99, 2.0, 5.0])
@pytest.mark.parametrize("absolute", [None, -0.001, 0.001])
@pytest.mark.parametrize("days", [499, 500])
def test_the_exploration_is_the_first_versions(t, absolute, days):
    numbers = excess(t, days=days)
    mine = cj.combined_judge(ex.EXPLORATION, days, True, numbers, absolute, 20)
    assert mine == ex.explore_judge(ex.EXPLORATION, days, True, numbers, absolute)


@pytest.mark.parametrize("hold", [5, 15, 120, 240, "next_event", None])
def test_a_holding_that_keeps_the_first_version_is_refused(hold):
    with pytest.raises(ValueError, match="第 1 版"):
        validated(excess(5.0), hold=hold)
    with pytest.raises(ValueError, match="第 1 版"):
        cj.calendar_series([], [], 0, 9, hold, None, None)


def test_trades_held_60_sessions_keep_the_first_version():
    assert validated(excess(5.0), hold=60) == ex.PASSED  # a daily portfolio
    with pytest.raises(ValueError, match="第 1 版"):
        cj.calendar_series([], [], 0, 9, 60, None, None)


@pytest.mark.parametrize(
    "side", [None, {"days": 1227, "t": 1.9}, {"days": 1227, "t": None}, {"t": 3.0}]
)
def test_a_validation_without_a_passed_exploration_is_refused(side):
    with pytest.raises(ValueError, match="exploration"):
        validated(excess(5.0), side=side)


def test_a_validation_without_a_threshold_is_refused():
    numbers = excess(0.4)  # combined with SIDE's 2.5 it is above 2
    assert cj.combined_t(1227, 2.5, 1153, 0.4) > ex.MIN_T
    with pytest.raises(ValueError, match="min_t"):
        cj.combined_judge(ex.VALIDATION, 1153, True, numbers, 0.001, 20, SIDE)
    assert validated(numbers) == ex.FORWARD_WATCH


def test_the_exploration_side_is_read_from_the_checked_report():
    row = {"verdict": ex.EXPLORATION_PASSED, "excess": excess(2.5, days=1227)}
    failed = {**row, "verdict": ex.EXPLORATION_FAILED}
    report = {"hypotheses": {"A": row, "B": failed}}
    assert cj.exploration_side(report, "A") == SIDE
    for name in ("B", "C"):
        with pytest.raises(ValueError, match="did not pass"):
            cj.exploration_side(report, name)


# --- the trades as one daily portfolio ----------------------------------------------


def test_the_parts_of_a_trade_sum_to_its_net():
    assert cj.day_parts([], 0.03) == [0.03]  # bought and sold the same session
    parts = cj.day_parts([-0.01, 0.02, 0.02], 0.05)
    assert parts == pytest.approx([-0.01, 0.03, 0.0, 0.03])


@pytest.fixture
def segment(golden_db, tmp_path, monkeypatch):  # noqa: F811
    """(the context, S1's exploration trades, first, last) on the golden DB."""

    compressed(monkeypatch, tmp_path)
    db = copy_of(golden_db, tmp_path)
    days = days_()

    def run(last=110):
        segments = {**tool.SEGMENTS, "exploration": (None, days[last])}
        monkeypatch.setattr(tool, "SEGMENTS", segments)
        monkeypatch.setattr(tool, "MIN_SEGMENT_DAYS", {"exploration": 5})
        monkeypatch.setattr(ex, "MIN_SEGMENT_DAYS", {"exploration": 5})
        ctx = one_process(
            lambda: tool.load(
                db, tool.load_from("exploration"), days[last], tmp_path / "raw"
            )
        )
        result = tool.run_segment(ctx, db, ["S1"], "exploration")["S1"]
        sessions = ctx.panel.sessions
        first = sessions.index(date.fromisoformat(result["window"]["first_session"]))
        return ctx, result["_trades"], first, len(sessions) - 1

    return run


def sums_match(ctx, trades, first, last):
    """Each trade alone: its parts sum to its net, its excess parts to its excess;
    all together: the first version's signal-date means."""

    index = {day: s for s, day in enumerate(ctx.panel.sessions)}
    for trade in trades:
        if trade["net"] is None:
            continue
        e, x = index[trade["fill_date"]], index[trade["exit_date"]]
        parts = cj.trade_parts(ctx.panel, trade, e, x)
        assert len(parts) == trade["holding"] == x - e + 1
        assert math.fsum(parts) == pytest.approx(trade["net"], abs=1e-12)
        alone = cj.trade_series(ctx, [trade], first, last, 20)
        assert len(alone["excess"]) == last - first + 1
        assert math.fsum(alone["excess"]) * 20 == pytest.approx(
            trade["excess"], abs=1e-12
        )
        held = set(range(e - first, x - first + 1))
        assert all(v == 0 for k, v in enumerate(alone["excess"]) if k not in held)
    series = cj.trade_series(ctx, trades, first, last, 20)
    for key, field in (("absolute", "net"), ("excess", "excess")):
        assert math.fsum(series[key]) * 20 == pytest.approx(
            math.fsum(tool.series(trades, field)), abs=1e-12
        )
    return series


def test_the_golden_trades_keep_the_first_versions_sums(segment):
    ctx, trades, first, last = segment()
    reasons = {t["exit_reason"] for t in trades if t["net"] is not None}
    assert {"stop", "target", "time", "delisted", "transferred"} <= reasons
    series = sums_match(ctx, trades, first, last)
    numbers = cj.series_numbers(series)
    assert numbers["excess"]["days"] == last - first + 1
    assert numbers["excess"]["t"] == lib.t_stat(series["excess"])  # overlap 1


def test_a_segment_end_is_the_exits_last_part(segment):
    ctx, trades, first, last = segment(last=95)
    reasons = [t["exit_reason"] for t in trades if t["net"] is not None]
    assert "segment_end" in reasons
    sums_match(ctx, trades, first, last)


# --- suspensions, on a panel in memory -------------------------------------------------

S, FIRST, LAST = 0, 1, 30


def memory_ctx(halted: dict[int, set[int]]):
    """Three stocks, 31 sessions; ``halted`` sessions have a bar that cannot trade."""

    sessions = days_()[: LAST + 1]
    series = {}
    for i in (1, 2, 3):
        item = series[i] = lib.Series(i)
        item.suspended.append(0)
        for s, day in enumerate(sessions):
            close = 100.0 + i * (s % 7) - 0.5 * s
            item.position[day] = s
            item.dates.append(day)
            item.session.append(s)
            values = (close - 0.4, close + 1.0, close - 1.0, close)
            for name, value in zip(("open", "high", "low", "close"), values):
                getattr(item, name).append(value)
            item.volume.append(3e6)
            item.scale.append(1.0)
            off = s in halted.get(i, ())
            item.suspended.append(item.suspended[-1] + off)
    panel = lib.Panel(sessions, series, {}, {}, {})
    market = SimpleNamespace(panel=panel, limits=lambda i, at: None)
    ctx = tool.Context(market=market, db=None, end=sessions[-1])
    ctx.universes[S] = [(item, S) for item in series.values()]
    return ctx


def held(ctx, i=1, hold=20):
    """Stock ``i`` signalled at ``S``, bought at the next open, no stop or target."""

    item = ctx.panel.series[i]
    bars = tool.TradeBars(ctx, item, S, LAST)
    entry = tool.er.Entry(1, item.open[FIRST] * (1 + tool.SLIPPAGE), "filled")
    state = tool.State("S1", {"kind": "select", "hold": hold})
    return tool._trade_row(
        ctx, state, S, item, None, bars, entry, 0, -1.0, None, LAST, {}
    )


def test_a_sale_delayed_by_a_suspension_keeps_the_sums():
    ctx = memory_ctx({1: {5, 20, 21}, 2: {20, 22}, 3: {22}})
    trade = held(ctx)
    sessions = ctx.panel.sessions
    assert trade["suspension_delayed"] and trade["exit_date"] == sessions[22]
    series = sums_match(ctx, [trade], FIRST, LAST)
    # no part on a session it could not trade; stocks 2 and 3, not sold on the
    # exit's session, have their difference on it
    for s in (5, 20, 21):
        assert series["absolute"][s - FIRST] == 0
    assert series["excess"][23 - FIRST] == 0


def test_a_segment_end_in_a_suspension_keeps_the_sums():
    ctx = memory_ctx({1: set(range(15, LAST + 1)), 2: {29, 30}})
    trade = held(ctx)
    assert trade["exit_reason"] == "segment_end"
    assert trade["exit_date"] == ctx.panel.sessions[LAST]
    series = sums_match(ctx, [trade], FIRST, LAST)
    assert series["absolute"][LAST - FIRST] < 0  # the selling costs only


def test_the_costs_are_on_the_fill_and_the_exit():
    ctx = memory_ctx({})
    item, trade = ctx.panel.series[1], held(ctx)
    bought = item.open[1] * (1 + pr.SLIPPAGE)
    parts = cj.trade_parts(ctx.panel, trade, 1, 20)
    assert parts[0] == pytest.approx(item.close[1] / bought - 1 - pr.FEE)
    assert parts[1] == pytest.approx((item.close[2] - item.close[1]) / bought)
    sold = item.close[20] * (1 - pr.SLIPPAGE) - item.close[19]
    assert parts[-1] == pytest.approx(sold / bought - pr.FEE - pr.TAX)


def test_a_trade_outside_the_segment_is_refused():
    ctx = memory_ctx({})
    with pytest.raises(ValueError, match="outside the segment"):
        cj.trade_series(ctx, [held(ctx)], FIRST, 10, 20)


# --- every new round names its version ---------------------------------------------------

FIRST_ROUND = 68  # rounds up to 66 are 第 1 版's; 67 registered nothing
VERDICT = {1: "explore_judge", 2: "combined_judge"}


def version_problem(name: str, source: str) -> str | None:
    """Why a round's tool does not say which 判定 it uses, or None.

    Only calls written in the tool's own file count: a tool that leaves the
    verdict to another module (``trade_research.run_segment``, as round 4 did)
    is refused too, and has to call the judge itself."""

    number = re.match(r"round(\d+)_", name)
    if number is None or int(number[1]) < FIRST_ROUND:
        return None
    tree = ast.parse(source)
    version = next(
        (
            node.value.value
            for node in tree.body
            if isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Constant)
            and any(getattr(t, "id", None) == "JUDGE_VERSION" for t in node.targets)
        ),
        None,
    )
    if version not in VERDICT:
        return f"{name}: JUDGE_VERSION = 1 or 2 is missing (evidence.md 判定)"
    called = {
        getattr(node.func, "attr", getattr(node.func, "id", None))
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
    }
    if called & set(VERDICT.values()) != {VERDICT[version]}:
        return (
            f"{name}: JUDGE_VERSION {version} judges by {VERDICT[version]} only, "
            "called in the tool's own file"
        )
    hashed = {
        read.id
        for node in tree.body
        if isinstance(node, ast.FunctionDef)
        and node.name in ("definitions", "definitions_sha256")
        for read in ast.walk(node)
        if isinstance(read, ast.Name)
    }
    if "JUDGE_VERSION" not in hashed:
        return f"{name}: JUDGE_VERSION is not in its definitions_sha256"
    return None


def test_every_round_from_68_on_names_its_version():
    paths = (ROOT / "tools" / "research").glob("round*.py")
    problems = [version_problem(p.stem, p.read_text(encoding="utf-8")) for p in paths]
    assert len(problems) > 50 and [p for p in problems if p] == []


def test_the_version_check_finds_each_mistake():
    hashed = "def definitions():\n    return [JUDGE_VERSION]\n"
    good = "JUDGE_VERSION = 2\n" + hashed + "cj.combined_judge()\n"
    assert version_problem("round68_research", good) is None
    assert version_problem("round66_research", "") is None
    old = good.replace("= 2", "= 1").replace("cj.combined", "ex.explore")
    assert version_problem("round70_ab1_research", old) is None
    for bad, why in (
        (good.replace("JUDGE_VERSION = 2\n", ""), "missing"),
        (good.replace("= 2", "= 3"), "missing"),
        (good.replace("cj.combined", "ex.explore"), "judges by"),
        (good + "ex.explore_judge()\n", "judges by"),
        (good.replace("[JUDGE_VERSION]", "[]"), "not in"),
    ):
        assert why in version_problem("round68_research", bad)
