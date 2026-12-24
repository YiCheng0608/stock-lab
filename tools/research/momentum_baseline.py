"""The rebuilt list, one simple momentum, its own pool and TAIEX side by side
(#1875, #1314 item 131).

只列不判: a description, never a test.  No hypothesis is registered, no t or p
value is computed and the validation segment is never rebuilt nor written.

The definitions are docs/spec/backtest_data.md「簡單動能四方比較」, fixed before
any return was computed (``PROPOSAL``, ``DECISION``):

- list and pool: #1842's stored rebuild (``--lists``), the top 5 and the whole
  pool, checked cell by cell against #1697 (``--evidence``);
- momentum: ``round10_research.mom_240_20`` over the pool's own liquid
  universe (``backtest_baseline.liquid_of`` at the pool's floor), high first,
  ties by ``portfolio_research.tie_break``, the top 5.  One definition, no
  option to change it;
- the three are traded by ``portfolio_research.simulate`` on the same list
  dates, sessions, accounts and costs; TAIEX is a reference (price index, no
  cost, not tradable);
- before costs: the same run with the engine's three cost constants at 0.
  The trades must be the same ones, a fixed factor apart;
- windows: ``hold_paired.pick_windows``; what was to be done next was fixed
  before the numbers (``verdict``).

Two steps, each its own file: ``momentum/<segment>.json``, then
``cells/<segment>-<pool>-K<hold>.json``.  A file already there is kept
(``--force`` redoes the cells asked for); the report is written once all the
cells exist.  The outputs carry no clock (``timings.json`` apart), so a rerun
is byte-identical.  Read only, refused as ``backtest_baseline``.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import inspect
import json
import math
import statistics
import sys
import time
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backtest_baseline as bb  # noqa: E402
import entry_compare as ec  # noqa: E402
import evidence_lib as lib  # noqa: E402
import hold_grid as hg  # noqa: E402
import hold_paired as hp  # noqa: E402
import perf_panel as pp  # noqa: E402
import portfolio_research as pr  # noqa: E402
import read_db  # noqa: E402
import round10_research as r10  # noqa: E402

VERSION = 1
DESIGN = "1875"
TOOL = "momentum_baseline"
_ISSUE = "https://github.com/YiCheng0608/stock-lab/issues/1875#issuecomment-"
PROPOSAL = _ISSUE + "8041119407"
DECISION = _ISSUE + "8041171317"
LABEL = "只列不判，探索段與已用段都看過，不能當成樣本外證據"
REFERENCE = "參考值，不能直接成交"
HOLDS = (5, 10, 20)
MAIN = {"short_pool": 5, "candidate_pool": 20}
SEGMENTS = ("explore", "used")
TOP = bb.TOP
DEPTH = 20  # ranks kept a day: a name gone before the buy is replaced
LISTS = "run1/lists"
TRADED = ("list", "momentum", "pool")
TAIEX = "taiex"
PAIRS = (
    ("list", "momentum"),
    ("list", "pool"),
    ("list", TAIEX),
    ("momentum", "pool"),
    ("momentum", TAIEX),
)
MAIN_PAIR = "list-momentum"
COSTS = ("net", "gross")
MISSING = ("suspended_or_no_close", "short_history", "far_or_near_missing")
# The rules fixed before the numbers.
WIN_SHARE = 0.6
WORSE_SHARE = 0.4
RENEWAL_FLOOR = 0.2
NOTES = (
    "「簡單動能 − 同池」不是動能的選股能力：動能不是從池裡選的，"
    "只能說它和池的等權組合差多少。",
    "候選池的續抱比例不是盲的：#1607 公開過 K＝20 的「前一天也在名單裡」，"
    "現行前 5 名是 23.3%（探索段）與 22.4%（已用段）。短線池沒有公開過。",
    "「最多省下」是續抱比例 × 來回成本，是上限，不是續抱的報酬。",
)


class MomentumError(Exception):
    """The run does not hold what the definitions promise."""


# --- the database on a read-only mount ------------------------------------------------


@contextmanager
def reading(db: Path) -> Iterator[None]:
    """Every connection of the run opened by ``read_db.open_db``, the entry of
    docs/ops/RESEARCH_DB.md: the research volume is mounted :ro, where the
    tools' own way fails once the last writer took the -shm along.  A database
    changed while it was read raises: that output is not to be used."""

    report = lib.research_report()
    own, before = report.connect_read_only, read_db._stamp(db)
    immutable = False

    def connect(path: Path):
        nonlocal immutable
        connection, unlocked = read_db.open_db(path)
        immutable = immutable or unlocked
        return connection

    report.connect_read_only = connect
    try:
        yield
    finally:
        report.connect_read_only = own
    if immutable and (read_db._side_files(db) or read_db._stamp(db) != before):
        raise MomentumError(f"{db} changed while it was read; use a new --out")


# --- the inputs ------------------------------------------------------------------------


def verify_lists(folder: Path) -> dict[str, str]:
    """{file: sha256} of #1842's stored lists, each equal to ``SHA256SUMS``."""

    listed = {}
    for line in (folder / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        if line.strip():
            digest, name = line.split(maxsplit=1)
            listed[name.lstrip("*").removeprefix("./")] = digest
    out = {}
    for segment in SEGMENTS:
        name = f"{LISTS}/{segment}.json"
        actual = hashlib.sha256((folder / name).read_bytes()).hexdigest()
        if listed.get(name) != actual:
            raise MomentumError(f"{name}: sha256 differs from SHA256SUMS")
        out[name] = actual
    return out


def days_of(rows: Sequence[Sequence[Any]], segment: str) -> list[bb.Day]:
    """Stored rows (day, short ids, candidate ids) as the engine's days."""

    def picks(ids):
        return [bb.Pick(name, rank, ()) for rank, name in enumerate(ids, start=1)]

    out = []
    for day, short, candidate in rows:
        parsed = date.fromisoformat(day)
        if bb.segment_of(parsed).key != segment:
            raise MomentumError(f"{day} is not in the segment {segment}")
        out.append(bb.Day(parsed, picks(short), picks(candidate), {}, ""))
    return out


# --- the momentum list -------------------------------------------------------------------


def floors() -> tuple[int, dict[str, float]]:
    """The products' liquidity: (sessions averaged, {pool: lots a day})."""

    from app import candidate_pool as cp
    from app import short_pool as sp

    return cp.DEFAULT_CONFIG.liquidity_days, {
        "short_pool": sp.DEFAULT_SHORT_CONFIG.min_average_lots,
        "candidate_pool": cp.DEFAULT_CONFIG.min_average_lots,
    }


def momentum_of(item: lib.Series, day: date) -> tuple[float | None, str]:
    """T's momentum, or None and why; only bars to T are read."""

    at = item.position[day]
    if item.is_suspended(at) or not item.close[at] > 0:
        return None, "suspended_or_no_close"
    if at < r10.MOM_FAR:
        return None, "short_history"
    value = r10.mom_240_20(item, at)
    return (None, "far_or_near_missing") if value is None else (value, "")


def momentum_day(
    panel: lib.Panel, taiex_days: Sequence[date], at: int
) -> tuple[dict[str, list[int]], dict[str, dict[str, int]]]:
    """The first ``DEPTH`` names of each pool's universe on ``taiex_days[at]``
    and, per pool, the size of the universe and the names not ranked."""

    average_days, lots = floors()
    day = taiex_days[at]
    sessions = bb.window_sessions(taiex_days, at, average_days)
    liquid = bb.liquid_of(panel, sessions, average_days, min(lots.values()))
    values = {name: momentum_of(panel.series[name], day) for name in liquid}
    ranked, counts = {}, {}
    for pool, floor in lots.items():
        universe = [name for name, traded in liquid.items() if traded >= floor]
        known = [name for name in universe if values[name][0] is not None]
        known.sort(key=lambda name: (-values[name][0], pr.tie_break(day, name)))
        ranked[pool] = known[:DEPTH]
        reasons = Counter(values[n][1] for n in universe if values[n][0] is None)
        counts[pool] = {
            "universe": len(universe),
            "ranked": len(known),
            **{reason: reasons.get(reason, 0) for reason in MISSING},
        }
    return ranked, counts


def momentum_lists(panel: lib.Panel, days: Sequence[bb.Day]) -> dict[str, Any]:
    """The momentum list of every list date (rows as ``days_of`` reads them)."""

    taiex_days = [day for day in panel.sessions if day in panel.index_close]
    position = {day: at for at, day in enumerate(taiex_days)}
    rows, totals = [], {pool: Counter() for pool in MAIN}
    for item in days:
        ranked, counts = momentum_day(panel, taiex_days, position[item.day])
        rows.append([item.day.isoformat(), *(ranked[pool] for pool in MAIN)])
        for pool in MAIN:
            totals[pool].update(counts[pool])
            totals[pool]["days_under_top"] += len(ranked[pool]) < TOP
    return {
        "days": rows,
        "coverage": {
            pool: {
                "list_dates": len(rows),
                **{
                    key: totals[pool][key]
                    for key in ("universe", "ranked", *MISSING, "days_under_top")
                },
            }
            for pool in MAIN
        },
    }


# --- one method's portfolio ----------------------------------------------------------------


@contextmanager
def costless() -> Iterator[None]:
    """The engine with its three cost constants at 0, always put back."""

    saved = pr.SLIPPAGE, pr.FEE, pr.TAX
    pr.SLIPPAGE = pr.FEE = pr.TAX = 0.0
    try:
        yield
    finally:
        pr.SLIPPAGE, pr.FEE, pr.TAX = saved


def cost_factor() -> float:
    """What a round trip leaves of 1 before any price change."""

    kept = (1.0 - pr.SLIPPAGE) * (1.0 - pr.FEE - pr.TAX)
    return kept / ((1.0 + pr.SLIPPAGE) * (1.0 + pr.FEE))


@dataclass
class Traded:
    """One method: the same trades after (``net``) and before costs."""

    returns: dict[str, list[float]]
    trades: dict[str, list[float | None]]  # by position; None while unsold
    invested: list[float]
    turnover: list[float]  # bought ÷ the equity of the session before
    positions: list[Any] = field(default_factory=list)
    counts: Mapping[str, int] = field(default_factory=dict)


def trade(picks, quote: Callable, first: int, last: int, hold: int, top: int | None):
    """``simulate`` with and without its costs, on the same trades."""

    net = pr.simulate(picks, quote, first, last, hold, top)
    with costless():
        gross = pr.simulate(picks, quote, first, last, hold, top)

    def same(p):
        return p.instrument_id, p.bought, p.sold, p.how

    if [same(p) for p in net.positions] != [same(p) for p in gross.positions]:
        raise MomentumError("the trades before and after costs are not the same")
    trades = {
        "net": [bb.trade_return(p) for p in net.positions],
        "gross": [bb.trade_return(p) for p in gross.positions],
    }
    factor = cost_factor()
    for after, before in zip(trades["net"], trades["gross"]):
        if after is None:
            continue
        if not math.isclose(1.0 + after, (1.0 + before) * factor, rel_tol=1e-9):
            raise MomentumError(f"a trade's cost is not the round trip: {after}")
    previous = [1.0, *net.equity[:-1]]
    return Traded(
        {
            "net": pr.daily_returns(net.equity),
            "gross": pr.daily_returns(gross.equity),
        },
        trades,
        net.invested,
        [b / p if p > 0 else 0.0 for b, p in zip(net.bought, previous)],
        net.positions,
        dict(net.counts),
    )


def _mean(values: Sequence[float]) -> float | None:
    return statistics.fmean(values) if values else None


def trade_stats(traded: Traded, kept: Sequence[bool]) -> dict[str, Any]:
    """The closed trades among ``kept``, before and after costs."""

    closed = {
        cost: [
            value
            for value, keep in zip(traded.trades[cost], kept, strict=True)
            if keep and value is not None
        ]
        for cost in COSTS
    }
    net = closed["net"]
    return {
        "trades": len(net),
        "win_rate": sum(v > 0 for v in net) / len(net) if net else None,
        "expectancy": _mean(net),
        "expectancy_gross": _mean(closed["gross"]),
    }


def curve_block(returns: Sequence[float]) -> dict[str, Any]:
    return {
        "return": ec.compounded(returns),
        "max_drawdown": pr.max_drawdown(list(returns)),
        "daily_stdev": statistics.stdev(returns) if len(returns) > 1 else None,
    }


def method_block(
    traded: Traded, gone: int, first_only: bool, samples: Mapping[str, Any]
) -> dict[str, Any]:
    """One traded method over the whole segment.  ``first`` counts a name held
    by several accounts once (perf_panel.md 第 4 點), ``every`` each buy."""

    flags = hg.first_flags(traded.positions) if first_only else []
    every = [True] * len(traded.positions)
    metrics = pr.curve_metrics(traded.returns["net"], traded.invested, traded.turnover)
    return {
        "samples": samples,
        "fills": hg.fills(traded.counts, gone, traded.positions, sum(flags)),
        "first": trade_stats(traded, [not f for f in flags]) if first_only else None,
        "every": trade_stats(traded, every),
        **{cost: curve_block(traded.returns[cost]) for cost in COSTS},
        "invested": metrics["invested"],
        "turnover": metrics["turnover"],
    }


# --- the windows -------------------------------------------------------------------------------


def paired(
    mine: Sequence[float], other: Sequence[float], dates: Sequence[date]
) -> dict[str, Any]:
    """Mine less the other, compounded window by window (a fraction)."""

    out = {}
    for width, stride in hp.STRIDES.items():
        windows, values = [], []
        for end in bb.window_ends(len(dates), width):
            span = slice(end + 1 - width, end + 1)
            windows.append((dates[span.start].isoformat(), dates[end].isoformat()))
            # Rounded as hold_paired: an equal pair is 0, not a float residue.
            values.append(
                round(ec.compounded(mine[span]) - ec.compounded(other[span]), 12)
            )
        main = hp.pick_windows(windows, stride, 0) if windows else []
        out[str(width)] = {
            "windows": len(main),
            "thin": len(main) < hp.MIN_WINDOWS,
            **(hp.summarize(values, windows, stride) if main else {}),
        }
    return out


def window_trades(
    traded: Traded, dates: Sequence[date], first: int
) -> dict[str, dict[str, Any]]:
    """The trades bought and sold inside one of the main windows.  The ones
    across a window's edge are left out and counted, as are the ones that
    touch no window (after the last one)."""

    out = {}
    for width, stride in hp.STRIDES.items():
        ends = bb.window_ends(len(dates), width)
        windows = [
            (dates[end + 1 - width].isoformat(), dates[end].isoformat()) for end in ends
        ]
        main = hp.pick_windows(windows, stride, 0) if windows else []
        spans = [(first + ends[i] + 1 - width, first + ends[i]) for i in main]
        kept, crossing = [], 0
        for p in traded.positions:
            sold = math.inf if p.sold is None else p.sold
            inside = any(a <= p.bought and sold <= b for a, b in spans)
            kept.append(inside)
            crossing += not inside and any(
                p.bought <= b and sold >= a for a, b in spans
            )
        out[str(width)] = {
            **trade_stats(traded, kept),
            "crossing": crossing,
            "outside": len(kept) - sum(kept) - crossing,
        }
    return out


# --- for item 132: how much of a list renews itself --------------------------------------------


def renewal(
    positions: Sequence[Any], names_at: Mapping[int, Sequence[int]]
) -> dict[str, Any]:
    """The positions whose name is still listed on the evening before the
    session they are due on (T+K−1): what a seller at T+K's close knows."""

    known = kept = unknown = 0
    for p in positions:
        names = names_at.get(p.due - 1)
        if names is None:
            unknown += 1
            continue
        known += 1
        kept += p.instrument_id in names
    return {
        "positions": known,
        "still_listed": kept,
        "share": kept / known if known else None,
        # The most a hold-on rule can save a trade: a whole round trip each.
        "saving_cap": kept / known * hg.sp.round_trip_bps()["total_bps"] / 1e4
        if known
        else None,
        "no_list": unknown,
    }


def overlap(
    mine: Mapping[int, Sequence[int]], other: Mapping[int, Sequence[int]]
) -> dict[str, Any]:
    shared = [len({*names} & {*other.get(s, ())}) for s, names in mine.items()]
    return {
        "list_dates": len(shared),
        "mean_share": _mean([count / TOP for count in shared]),
        "none_share": sum(not count for count in shared) / len(shared)
        if shared
        else None,
    }


# --- one cell ------------------------------------------------------------------------------------


def compare_cell(
    market,
    days: Sequence[bb.Day],
    momentum: Sequence[bb.Day],
    statuses: Mapping[int, str],
    end: int,
    regimes_at: Mapping[date, str],
    pool: str,
    hold: int,
    expected: Mapping[str, Any] | None,
    progress: Callable[[str], None] = lambda text: None,
) -> dict[str, Any]:
    """One pool and K of one segment.  ``expected`` is #1697's cell; when the
    list or its pool differs from it nothing else is traded."""

    panel = market.panel
    if [item.day for item in days] != [item.day for item in momentum]:
        raise MomentumError("the two lists do not have the same dates")
    ended = bb.last_bars(panel, statuses)
    part = bb.baseline(
        market, days, statuses, end, regimes_at, progress, holds={pool: (hold,)}
    )
    grid = ec.grid_cell(part, days, pool, hold, panel, ended, end)
    problems = [] if expected is None else ec.differing(grid, expected)
    out: dict[str, Any] = {
        "pool": pool,
        "hold": hold,
        "baseline_check": "not_checked"
        if expected is None
        else ("different" if problems else "same"),
        "baseline_differences": problems[:50],
    }
    if problems:
        return out
    position = {day: k for k, day in enumerate(panel.sessions)}
    span = bb.variant_span([position[item.day] for item in days], end, hold)
    if span is None:
        raise MomentumError(f"no list date of {pool} is sold in the segment")
    kept, first, last = span
    quote = bb.exit_quote(market, ended)
    data = part["variants"][f"{pool}:K{hold}:pool"]
    dates, taiex = data["_dates"], data["_taiex"]
    if any(value is None for value in taiex):
        raise MomentumError("TAIEX has no close on a session of the segment")
    methods, traded, reached = {}, {}, {}
    for name in TRADED:
        source = momentum if name == "momentum" else days
        top = None if name == "pool" else TOP
        names = {
            position[item.day]: bb.selected_ids(getattr(item, bb._attr(pool)))
            for item in source
        }
        picks = bb.tradable_picks({s + 1: names[s] for s in kept}, ended, Counter())
        result = trade(picks, quote, first, last, hold, top)
        due = {s: hg.due_names(names[s], s + 1, ended, top) for s in names}
        traded[name] = result
        reached[name] = {s: found for s, (found, _gone) in due.items()}
        methods[name] = method_block(
            result,
            sum(due[s][1] for s in kept),
            top is not None,
            pp.maturity(
                hg.list_days(source, pool, "pool" if top is None else "top5"),
                "pool" if top is None else "top5",
                list(panel.sessions),
                end,
                hold,
            ),
        )
        methods[name]["windows"] = window_trades(result, dates, first)
        if top is not None:
            methods[name]["renewal"] = renewal(result.positions, reached[name])
        progress(f"{pool} K={hold} {name}: done")
    for name, key in (("list", "top5"), ("pool", "pool")):
        stored = part["variants"][f"{pool}:K{hold}:{key}"]["_returns"]
        if traded[name].returns["net"] != stored:
            raise MomentumError(f"{name}: not the baseline's daily returns")
        if methods[name]["fills"] != grid[key]["fills"]:
            raise MomentumError(f"{name}: not the baseline's fills")
    curves = {name: traded[name].returns for name in TRADED}
    curves[TAIEX] = {cost: taiex for cost in COSTS}
    out.update(
        first_session=dates[0].isoformat(),
        last_session=dates[-1].isoformat(),
        list_dates=len(kept),
        list_dates_past_the_segment=len(days) - len(kept),
        methods=methods,
        taiex={**curve_block(taiex), "note": REFERENCE},
        paired={
            f"{a}-{b}": {
                cost: paired(curves[a][cost], curves[b][cost], dates) for cost in COSTS
            }
            for a, b in PAIRS
        },
        overlap=overlap(
            {s: reached["list"][s] for s in kept},
            {s: reached["momentum"][s] for s in kept},
        ),
    )
    return out


# --- what was fixed before the numbers --------------------------------------------------------------


def verdict(cells: Mapping[tuple[str, int], Mapping[str, Any]], pool: str):
    """The rules of ``PROPOSAL`` for one pool, on the net windows of the list
    less the momentum.  ``cells``: (segment, K) of the pool.  It only decides
    how #1314's item 132 compares, never that a list works."""

    main = MAIN[pool]

    def windows(segment: str, hold: int, width: int) -> Mapping[str, Any]:
        return cells[segment, hold]["paired"][MAIN_PAIR]["net"][str(width)]

    w60, w120 = windows("explore", main, 60), windows("explore", main, 120)
    share = w60["wins"] / w60["windows"]
    medians = [
        w120["median"],
        windows("used", main, 60)["median"],
        *(windows("explore", hold, 60)["median"] for hold in HOLDS if hold != main),
    ]
    better = {
        "explore_60": w60["median"] > 0 and share >= WIN_SHARE,
        "other_starts": w60["median_low"] > 0,
        "explore_120": medians[0] > 0,
        "used_60": medians[1] > 0,
        "other_holds": all(value > 0 for value in medians[2:]),
    }
    worse = (
        w60["median"] < 0
        and share <= WORSE_SHARE
        and w60["median_high"] < 0
        and all(value < 0 for value in medians)
    )
    shares = {
        segment: cells[segment, main]["methods"]["list"]["renewal"]["share"]
        for segment in SEGMENTS
    }
    beats = all(better.values())
    if any(value is None or value < RENEWAL_FLOOR for value in shares.values()):
        following = "skip"
    else:
        following = "against_list" if beats else "against_list_and_momentum"
    return {
        "pool": pool,
        "hold": main,
        "conditions": better,
        "result": "better" if beats else ("worse" if worse else "unclear"),
        "renewal": shares,
        "item_132": following,
    }


# --- the definitions -----------------------------------------------------------------------------------


def definitions() -> dict[str, Any]:
    """Everything the comparison is defined by (``definitions_sha256``)."""

    own = [
        days_of, floors, momentum_of, momentum_day, momentum_lists, costless,
        cost_factor, trade, trade_stats, curve_block, method_block, paired,
        window_trades, renewal, overlap, compare_cell, verdict,
    ]  # fmt: skip
    imported = [
        r10.mom_240_20, pr.tie_break, pr.curve_metrics, hp.pick_windows, hp.summarize,
        ec.grid_cell, ec.differing, ec.compounded,
    ]  # fmt: skip
    return {
        "version": VERSION,
        "design": DESIGN,
        "proposal": PROPOSAL,
        "decision": DECISION,
        "label": LABEL,
        "holds": list(HOLDS),
        "main": MAIN,
        "segments": list(SEGMENTS),
        "top": TOP,
        "depth": DEPTH,
        "momentum": {"far": r10.MOM_FAR, "near": r10.MOM_NEAR},
        "floors": floors()[1],
        "liquidity_days": floors()[0],
        "pairs": [list(pair) for pair in PAIRS],
        "strides": {str(k): v for k, v in hp.STRIDES.items()},
        "min_windows": hp.MIN_WINDOWS,
        "notes": list(NOTES),
        "rules": [WIN_SHARE, WORSE_SHARE, RENEWAL_FLOOR],
        "hold_grid": hg.definitions_sha256(),
        "code": {
            f"{'own' if f in own else f.__module__}.{f.__qualname__}": hashlib.sha256(
                inspect.getsource(f).encode("utf-8")
            ).hexdigest()
            for f in (*own, *imported)
        },
    }


def definitions_sha256() -> str:
    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- the two steps ---------------------------------------------------------------------------------------


def cell_path(out: Path, segment: str, pool: str, hold: int) -> Path:
    return out / "cells" / f"{segment}-{pool}-K{hold}.json"


def run(
    db: Path,
    out: Path,
    lists: Path,
    evidence: Path | None,
    segments: Sequence[str] = SEGMENTS,
    pools: Sequence[str] = tuple(MAIN),
    holds: Sequence[int] = HOLDS,
    force: bool = False,
    first_t: date = bb.FIRST_T,
    progress: Callable[[str], None] = lambda text: None,
) -> list[str]:
    """The missing files, then the report.  The cells whose baseline is not
    #1697's come back (the caller stops on them)."""

    started, timings = time.monotonic(), {}
    for folder in (lists, evidence):
        if folder is not None and out.resolve().is_relative_to(folder.resolve()):
            raise MomentumError("--out is inside an evidence directory (read only)")
    lists_sha256 = verify_lists(lists)
    grids = evidence_sha256 = None
    if evidence is not None:
        evidence_sha256 = hp.verify_inputs(evidence)
        grids = ec.read_json(evidence / "run" / "tables.json")["segments"]
    out.mkdir(parents=True, exist_ok=True)
    copy = pr.copy_facts(db)
    source = {
        "latest": copy["latest"],
        "alembic": copy["alembic"],
        "first_t": first_t.isoformat(),
        "definitions_sha256": definitions_sha256(),
        "tool_commit": lib._load("explore_research").tool_commit(),
        "lists_1842_sha256": lists_sha256,
        "evidence_1697_sha256": evidence_sha256,
    }
    market = statuses = regimes_at = None

    def loaded():
        nonlocal market, statuses, regimes_at
        if market is None:
            tick = time.monotonic()
            market, statuses = ec.load_market(db, out, first_t)
            regimes_at = bb.regimes_by_day(market.panel)
            timings["load_market"] = time.monotonic() - tick
        return market

    stopped = False
    for segment in segments:
        stored = ec.read_json(lists / LISTS / f"{segment}.json")
        days = days_of(stored["days"], segment)
        if not days:
            continue
        path = out / "momentum" / f"{segment}.json"
        if not path.exists():
            panel = loaded().panel
            tick = time.monotonic()
            made = momentum_lists(panel, days)
            ec.write_json(path, {"source": source, "segment": segment, **made})
            timings[f"momentum-{segment}"] = time.monotonic() - tick
            progress(f"momentum {segment}: {len(days)} list dates")
        ranked = ec.read_json(path)
        ec._same_source(path, ranked, source)
        momentum = days_of(ranked["days"], segment)
        for pool in pools:
            for hold in holds:
                target = cell_path(out, segment, pool, hold)
                if stopped:
                    continue
                if target.exists() and not force:
                    ec._same_source(target, ec.read_json(target), source)
                    progress(f"{target.name}: kept")
                    continue
                loaded()
                tick = time.monotonic()
                end = bb.segment_end(
                    market.panel.sessions,
                    next(s for s in bb.SEGMENTS if s.key == segment),
                )
                expected = (
                    None if grids is None else grids[segment]["pools"][pool][str(hold)]
                )
                cell = compare_cell(
                    market, days, momentum, statuses, end, regimes_at, pool, hold,
                    expected, progress,
                )  # fmt: skip
                ec.write_json(target, {"source": source, "segment": segment, **cell})
                timings[target.stem] = time.monotonic() - tick
                stopped = cell["baseline_check"] == "different"
    cells = {
        path.stem: ec.read_json(path)
        for segment in SEGMENTS
        for pool in MAIN
        for hold in HOLDS
        if (path := cell_path(out, segment, pool, hold)).exists()
    }
    different = [k for k, c in cells.items() if c["baseline_check"] == "different"]
    if not different and len(cells) == len(SEGMENTS) * len(MAIN) * len(HOLDS):
        for name, cell in cells.items():
            ec._same_source(Path(name), cell, source)
        coverage = {
            segment: ec.read_json(out / "momentum" / f"{segment}.json")["coverage"]
            for segment in SEGMENTS
        }
        write_report(out, list(cells.values()), coverage, source)
    peak = lib._load("backtest_research").peak_memory_gb()
    ec.write_json(
        out / "timings.json",
        {
            **{key: round(value, 1) for key, value in timings.items()},
            "elapsed": round(time.monotonic() - started, 1),
            "peak_memory_gb": None if peak is None else round(peak, 2),
        },
    )
    return different


# --- the report ----------------------------------------------------------------------------------------------

NAMES = {
    "list": "現行名單",
    "momentum": "簡單動能",
    "pool": "同池等權",
    TAIEX: f"加權指數（{REFERENCE}）",
}
SHORT = {**NAMES, TAIEX: "加權指數"}
RESULTS = {
    "better": "現行名單比簡單動能好",
    "worse": "沒有比簡單動能好（比較差）",
    "unclear": "沒有比簡單動能好（分不出）",
}
FOLLOWING = {
    "skip": "不做續抱",
    "against_list": "照排，只跟現行名單比",
    "against_list_and_momentum": "照排，要同時贏現行名單與簡單動能",
}
CONDITIONS = {
    "explore_60": "探索段 60 日窗",
    "other_starts": "換起點",
    "explore_120": "探索段 120 日窗",
    "used_60": "已用段 60 日窗",
    "other_holds": "另外兩個 K",
}


def head(cell: Mapping[str, Any]) -> list[Any]:
    mark = "（主看）" if cell["hold"] == MAIN[cell["pool"]] else ""
    return [
        hp.SEGMENTS[cell["segment"]], hp.POOLS[cell["pool"]], f"{cell['hold']}{mark}",
    ]  # fmt: skip


def four_table(cells: Sequence[Mapping[str, Any]]) -> list[str]:
    """The four side by side, before and after costs."""

    pct, rows = ec._pct, []
    for cell in cells:
        for name in TRADED:
            m = cell["methods"][name]
            f, s, first = m["fills"], m["samples"], m["first"] or {}
            thin = f"（{hp.THIN}）" if s["independent"] < hp.MIN_WINDOWS else ""
            rows.append(
                [
                    *head(cell), NAMES[name], s["matured"], f"{s['independent']}{thin}",
                    f["due"], f["bought"], pct(f["fill_rate"], 1),
                    f"{f['limit_up']}／{f['not_tradable']}／{f['gone_before_buy']}",
                    f"{first.get('trades', '—')}／{m['every']['trades']}",
                    pct(m["every"]["win_rate"], 1),
                    pct(first.get("expectancy_gross")), pct(first.get("expectancy")),
                    pct(m["every"]["expectancy_gross"]), pct(m["every"]["expectancy"]),
                    pct(m["gross"]["return"]), pct(m["net"]["return"]),
                    pct(m["net"]["max_drawdown"]), pct(m["net"]["daily_stdev"]),
                    pct(m["invested"], 1),
                    f"{m['turnover']:.1f}",
                ]
            )  # fmt: skip
        t = cell["taiex"]
        rows.append(
            [*head(cell), NAMES[TAIEX], *["—"] * 11, pct(t["return"]),
             pct(t["return"]), pct(t["max_drawdown"]), pct(t["daily_stdev"]),
             "—", "—"]
        )  # fmt: skip
    return hp.table(
        ["段", "池", "K", "對象", "成熟名單日", "獨立樣本", "應買", "買進", "成交率",
         "沒買到：鎖漲停／不能買／已下市", "筆數：第一筆／全部", "勝率（全部）",
         "期望（第一筆，成本前）", "淨期望（第一筆）", "期望（全部，成本前）",
         "淨期望（全部）", "組合報酬（成本前）", "組合報酬", "最大回撤",
         "每日報酬標準差", "平均投入比例", "年換手（倍）"],
        rows,
    )  # fmt: skip


def paired_table(cells: Sequence[Mapping[str, Any]], cost: str) -> list[str]:
    points, pct, rows = ec._points, ec._pct, []
    for cell in cells:
        for a, b in PAIRS:
            for width, w in cell["paired"][f"{a}-{b}"][cost].items():
                pair = f"{SHORT[a]} − {SHORT[b]}"
                if not w["windows"]:
                    rows.append([*head(cell), pair, width, 0, *["—"] * 6, hp.THIN])
                    continue
                rows.append(
                    [
                        *head(cell), pair, width, w["windows"], points(w["median"]),
                        f"{points(w['worst'])}（{w['worst_start']}～{w['worst_end']}）",
                        f"{w['wins']}/{w['windows']}",
                        points(w["median_without_first"]),
                        f"{points(w['median_low'])}～{points(w['median_high'])}",
                        f"{pct(w['win_share_low'], 0)}～{pct(w['win_share_high'], 0)}",
                        hp.THIN if w["thin"] else "",
                    ]
                )  # fmt: skip
    return hp.table(
        ["段", "池", "K", "配對", "窗", "窗數", "中位數", "最差窗", "贏的窗",
         "拿掉第一個窗的中位數", "各起點中位數", "各起點贏的比例", "標示"],
        rows,
    )  # fmt: skip


def window_table(cells: Sequence[Mapping[str, Any]]) -> list[str]:
    rows = [
        [*head(cell), NAMES[name], width, w["trades"], w["crossing"], w["outside"],
         ec._pct(w["win_rate"], 1), ec._pct(w["expectancy_gross"]),
         ec._pct(w["expectancy"])]
        for cell in cells
        for name in TRADED
        for width, w in cell["methods"][name]["windows"].items()
    ]  # fmt: skip
    return hp.table(
        ["段", "池", "K", "對象", "窗", "窗內筆數", "跨窗排除", "不在任何窗",
         "勝率", "期望（成本前）", "淨期望"],
        rows,
    )  # fmt: skip


def renewal_table(cells: Sequence[Mapping[str, Any]]) -> list[str]:
    rows = []
    for cell in cells:
        for name in ("list", "momentum"):
            m = cell["methods"][name]
            r = m["renewal"]
            rows.append(
                [*head(cell), NAMES[name], r["positions"], ec._pct(r["share"], 1),
                 ec._points(r["saving_cap"]), ec._pct(m["first"]["expectancy"]),
                 ec._pct(m["every"]["expectancy"]), r["no_list"],
                 ec._pct(cell["overlap"]["mean_share"], 1),
                 ec._pct(cell["overlap"]["none_share"], 1)]
            )  # fmt: skip
    return hp.table(
        ["段", "池", "K", "對象", "部位", "續抱比例", "最多省下（每筆，百分點）",
         "淨期望（第一筆）", "淨期望（全部）", "那天沒有名單",
         "兩份名單每天重疊", "完全不重疊的天數"],
        rows,
    )  # fmt: skip


def coverage_table(coverage: Mapping[str, Mapping[str, Any]]) -> list[str]:
    rows = [
        [hp.SEGMENTS[segment], hp.POOLS[pool], c["list_dates"], c["universe"],
         c["ranked"], *(c[reason] for reason in MISSING), c["days_under_top"]]
        for segment, pools in coverage.items()
        for pool, c in pools.items()
    ]  # fmt: skip
    return hp.table(
        ["段", "池", "名單日", "流動母體（檔次）", "排得出名次", "T 停牌或沒有收盤",
         "日線不足 241 根", "T−20 或 T−240 缺值", f"不足 {TOP} 檔的天數"],
        rows,
    )  # fmt: skip


def verdict_table(verdicts: Sequence[Mapping[str, Any]]) -> list[str]:
    rows = [
        [hp.POOLS[v["pool"]], v["hold"],
         *("符合" if v["conditions"][key] else "不符" for key in CONDITIONS),
         RESULTS[v["result"]],
         "／".join(ec._pct(v["renewal"][s], 1) for s in SEGMENTS),
         FOLLOWING[v["item_132"]]]
        for v in verdicts
    ]  # fmt: skip
    return hp.table(
        ["池", "K", *CONDITIONS.values(), "結果", "續抱比例：探索／已用", "第 132 項"],
        rows,
    )


def markdown(
    cells: Sequence[Mapping[str, Any]],
    coverage: Mapping[str, Mapping[str, Any]],
    source: Mapping[str, Any],
    verdicts: Sequence[Mapping[str, Any]],
) -> str:
    checked = {cell["baseline_check"] for cell in cells} == {"same"}
    sections = [
        ("事先寫死的續做規則（只決定第 132 項怎麼比，不代表有效）",
         verdict_table(verdicts) if verdicts else ["還沒有全部的格。"]),
        ("四方並列（整段）", four_table(cells)),
        ("配對差，成本後（百分點）", paired_table(cells, "net")),
        ("配對差，成本前（百分點）", paired_table(cells, "gross")),
        ("不重疊窗內的每筆", window_table(cells)),
        ("續抱比例與名單重疊", renewal_table(cells)),
        ("動能的缺值", coverage_table(coverage)),
    ]  # fmt: skip
    lines = [
        f"# 簡單動能四方比較（{TOOL} 第 {VERSION} 版，#{DESIGN}）",
        "",
        f"**{LABEL}。**",
        "",
        f"- 定義：[草案]({PROPOSAL})、[決定]({DECISION})",
        f"- `tool_commit` `{source['tool_commit']}`；`definitions_sha256` "
        f"`{source['definitions_sha256']}`",
        f"- 研究 DB：最新交易日 {source['latest']}，alembic `{source['alembic']}`",
        "- 現行名單與同池："
        + ("每一格都和 #1697 完全相同" if checked else "沒有核對 #1697")
        + "。驗證段沒有輸出。",
        f"- 加權指數是{REFERENCE}：價格指數，不含股利、不扣成本，第一天就滿倉。",
        *(f"- {note}" for note in NOTES),
        "",
    ]
    for title, table in sections:
        lines += [f"## {title}", "", *table, ""]
    return "\n".join(lines)


def write_csv(path: Path, cells: Sequence[Mapping[str, Any]]) -> None:
    """One row per cell × pair × costs × window length."""

    rows = [
        {"segment": cell["segment"], "pool": cell["pool"], "hold": cell["hold"],
         "pair": pair, "costs": cost, "window": width, **w}
        for cell in cells
        for pair, costs in cell["paired"].items()
        for cost, widths in costs.items()
        for width, w in widths.items()
    ]  # fmt: skip
    fields = list(dict.fromkeys(name for row in rows for name in row))
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def write_report(
    out: Path,
    cells: Sequence[Mapping[str, Any]],
    coverage: Mapping[str, Mapping[str, Any]],
    source: Mapping[str, Any],
) -> None:
    verdicts = [
        verdict({(c["segment"], c["hold"]): c for c in cells if c["pool"] == pool}, pool)
        for pool in MAIN
    ]  # fmt: skip
    ec.write_json(out / "verdict.json", {"source": source, "pools": verdicts})
    (out / "summary.md").write_text(
        markdown(cells, coverage, source, verdicts), encoding="utf-8"
    )
    write_csv(out / "paired.csv", cells)


# --- the command line -------------------------------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"{TOOL}.py", description=__doc__)
    parser.add_argument("--db", required=True, help="the research DB (read only)")
    parser.add_argument("--out", required=True)
    parser.add_argument("--lists", required=True, help="evidence/1842 (read only)")
    parser.add_argument("--evidence", help="evidence/1697, to check the baseline")
    parser.add_argument("--segment", choices=SEGMENTS, action="append")
    parser.add_argument("--pool", choices=tuple(MAIN), action="append")
    parser.add_argument("--hold", type=int, choices=HOLDS, action="append")
    parser.add_argument("--force", action="store_true", help="redo the cells asked for")
    parser.add_argument(
        "--first",
        type=date.fromisoformat,
        default=bb.FIRST_T,
        help=f"the lists' first date (default {bb.FIRST_T}): where the bars start",
    )
    parser.add_argument("--min-free-gb", type=float, default=bb.MIN_FREE_GB)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(sys.argv[1:] if argv is None else argv)
    db = Path(args.db)
    problems = lib._load("exit_research").refusals(db, args.min_free_gb)
    if problems:
        print(json.dumps({"refused": problems}))
        return 2
    with reading(db):
        different = run(
            db,
            Path(args.out),
            Path(args.lists),
            Path(args.evidence) if args.evidence else None,
            args.segment or SEGMENTS,
            args.pool or tuple(MAIN),
            args.hold or HOLDS,
            args.force,
            args.first,
            progress=lambda text: print(text, file=sys.stderr, flush=True),
        )
    print(json.dumps({"out": args.out, "baseline_differs": different}))
    return 3 if different else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
