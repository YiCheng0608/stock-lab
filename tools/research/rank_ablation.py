"""Which part of the rank carries the top 5: a source, or the 5-session move?
(#1905, #1314 item 138)

只列不判: a description of two segments already seen, never a test.  Nothing
is registered and there is no option for the validation or reserve segments.

Two steps.  ``--ranks`` rebuilds each list date's pools with what the rank
reads (the sources and the 5-session move, ``ranks/<segment>.json``), checks
them against ``evidence/1842`` and counts how many of the top 5 each ablation
changes (``overlap.json``).  It reads no price after T and computes no return.

The whole run goes on to the returns, on the same trades engine, dates, money
and costs as ``momentum_gap`` (#1896); each cell must first reproduce #1697,
#1875 and #1896:

- **Ablations** (``cells/``): the top 5 as it is less the top 5 without one
  part, each day, with ``momentum_gap``'s block intervals.  Only the order
  changes.  Without the move the ties of a count have no order left: the mean
  of ``DRAWS`` fixed neutral orders.
- **Same batch** (``batch/``): the short pool's top 5, the same dates, names
  and buys, sold after 5, 10 and 20 sessions.

The definitions are docs/spec/backtest_data.md「名次拆解」, fixed before any
return was computed (``PROPOSAL``, ``DECISION``).  Every daily series is
written.  The outputs carry no clock (``timings.json`` apart), so a rerun is
byte-identical.  Read only, refused as ``backtest_baseline``.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import inspect
import json
import math
import multiprocessing
import statistics
import sys
import time
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backtest_baseline as bb  # noqa: E402
import entry_compare as ec  # noqa: E402
import evidence_lib as lib  # noqa: E402
import hold_grid as hg  # noqa: E402
import hold_paired as hp  # noqa: E402
import momentum_baseline as mb  # noqa: E402
import momentum_gap as mg  # noqa: E402
import news_direction as nd  # noqa: E402
import portfolio_research as pr  # noqa: E402

VERSION = 1
DESIGN = "1905"
TOOL = "rank_ablation"
_ISSUE = "https://github.com/YiCheng0608/stock-lab/issues/1905#issuecomment-"
PROPOSAL = _ISSUE + "8073824969"
DECISION = _ISSUE + "8073919854"
LABEL = mb.LABEL
HOLDS, SEGMENTS, MAIN, TOP = mb.HOLDS, mb.SEGMENTS, mb.MAIN, mb.TOP
MOVE = "return_5d"
SOURCES = {"short_pool": bb.SHORT_KEPT, "candidate_pool": bb.CANDIDATE_KEPT}
CHUNK = 50  # list dates a process rebuilds at a time
DRAWS = 20  # neutral orders averaged where the move no longer breaks the ties

SAME_TOP = 0.90  # at least this share of the top 5 kept: no return is computed
NOTES = (
    "拿掉一項的差不能相加：各項一起決定名次，加起來不等於前 5 名贏同池的部分。",
    "「有貢獻」是這一項在現行名次裡的作用，不代表照它買會賺，也不是拿掉它會賠。",
    "「分不出來」是樣本不夠，不等於沒有作用。",
)

# One stock of a rebuilt pool: its id, its sources and its 5-session move.
Row = tuple[int, tuple[str, ...], float | None]


class AblationError(Exception):
    """The run does not hold what the definitions promise."""


# --- several processes, the same output ---------------------------------------------------

_work: Callable | None = None


def _call(at: int) -> Any:
    return _work(at)  # type: ignore[misc]


def spread(work: Callable[[int], Any], count: int, jobs: int) -> Iterator[Any]:
    """``work(0)`` … ``work(count − 1)`` in that order, on ``jobs`` forked
    processes that share the loaded market; an error in one ends the run."""

    global _work
    if jobs == 1 or count == 1:
        yield from map(work, range(count))
        return
    _work = work
    try:
        with multiprocessing.get_context("fork").Pool(min(jobs, count)) as workers:
            yield from workers.imap(_call, range(count))
    finally:
        _work = None


# --- the ranks -------------------------------------------------------------------------


def strength(move: float | None) -> float:
    return -1.0 if move is None else abs(move)


def neutral(day: date, name: int, draw: int) -> str:
    """The order inside a tie without the move: a fixed hash, no feature in it."""

    return hashlib.sha256(f"{DESIGN}:{draw}:{day}:{name}".encode()).hexdigest()


def reorder(rows: Sequence[Row], day: date, drop: str | None, draw: int = 0):
    """The ids of one pool ranked without ``drop`` (None: the rank as it is).

    A dropped source no longer counts; a stock it alone named stays, last.
    Every other key is ``candidate_pool.Entry.sort_key``'s of tier 5."""

    def key(row: Row):
        name, sources, move = row
        count = len(sources) - (drop in sources)
        if drop == MOVE:
            return -count, neutral(day, name, draw)
        return -count, -strength(move), name

    return [row[0] for row in sorted(rows, key=key)]


def ablations(pool: str) -> tuple[str, ...]:
    return (*SOURCES[pool], MOVE)


def draws(drop: str | None) -> int:
    return DRAWS if drop == MOVE else 1


def rows_of(entries: Sequence[Any], pool: str) -> list[Row]:
    """The selected entries in the product's order, all of tier 5."""

    out = []
    for entry in entries:
        if not entry.selected:
            continue
        unknown = set(entry.hits) - set(SOURCES[pool])
        if unknown or entry.tier != 5:
            raise AblationError(f"not a rebuilt source of {pool}: {sorted(entry.hits)}")
        out.append(
            (entry.instrument_id, tuple(sorted(entry.hits)), entry.features[MOVE])
        )
    return out


def session_of(db: Path):
    """``bb.orm_session`` on the read-only entry (docs/ops/RESEARCH_DB.md)."""

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from sqlalchemy.pool import StaticPool

    engine = create_engine(
        "sqlite://", creator=lambda: lib.connect_read_only(db), poolclass=StaticPool
    )
    return Session(engine), engine


def rebuilt_ranks(
    panel: lib.Panel,
    db: Path,
    stored: Sequence[Sequence[Any]],
) -> list[list[Any]]:
    """[day, short rows, candidate rows] of #1842's list dates; refuses a day
    whose names or order are not the stored ones, or not ``reorder``'s."""

    taiex_days = [day for day in panel.sessions if day in panel.index_close]
    at_of = {day: at for at, day in enumerate(taiex_days)}
    session, engine = session_of(db)
    out = []
    try:
        for text, *lists in stored:
            day = date.fromisoformat(text)
            item = bb.rebuild_day(panel, taiex_days, at_of[day], session)
            found = [text]
            for pool, names in zip(MAIN, lists, strict=True):
                rows = rows_of(getattr(item, bb._attr(pool)), pool)
                if [row[0] for row in rows] != names:
                    raise AblationError(f"{text} {pool}: not #1842's list")
                if reorder(rows, day, None) != names:
                    raise AblationError(f"{text} {pool}: not the product's order")
                found.append(rows)
            out.append(found)
    finally:
        session.close()
        engine.dispose()
    return out


def each_day(ranks: Sequence[Sequence[Any]], pool: str) -> Iterator[tuple[date, list]]:
    at = 1 + list(MAIN).index(pool)
    for item in ranks:
        yield (
            date.fromisoformat(item[0]),
            [(name, tuple(sources), move) for name, sources, move in item[at]],
        )


# --- how much of the top 5 each ablation changes (no return) -----------------------------


def overlap_block(ranks: Sequence[Sequence[Any]], pool: str) -> dict[str, Any]:
    """The top 5 as they are and without each part; counts only."""

    days = list(each_day(ranks, pool))
    tops = [set(reorder(rows, day, None)[:TOP]) for day, rows in days]
    out: dict[str, Any] = {
        "list_dates": len(days),
        "pool_size": statistics.fmean(len(rows) for _, rows in days),
        "exact_move_ties": 0,
        "without_a_move": 0,
        "cut_inside_a_count": 0,
        "tied_at_the_cut": 0.0,
        "ablations": {},
    }
    tied = []
    for (_, rows), top in zip(days, tops):
        out["without_a_move"] += sum(move is None for _, _, move in rows)
        moves = [(len(s), strength(move)) for _, s, move in rows]
        out["exact_move_ties"] += len(moves) - len(set(moves))
        if len(rows) > TOP:
            fifth, sixth = moves[TOP - 1][0], moves[TOP][0]
            out["cut_inside_a_count"] += fifth == sixth
            if fifth == sixth:
                tied.append(sum(count == fifth for count, _ in moves))
    out["tied_at_the_cut"] = statistics.fmean(tied) if tied else None
    for drop in ablations(pool):
        shares, changed, order_changed = [], [], []
        for (day, rows), top in zip(days, tops):
            whole = [row[0] for row in rows]
            for draw in range(draws(drop)):
                mine = reorder(rows, day, drop, draw)
                shares.append(len(top & set(mine[:TOP])) / max(1, len(top)))
                changed.append(set(mine[:TOP]) != top)
                order_changed.append(mine != whole)
        in_top = sum(
            drop in sources for (_, rows), top in zip(days, tops)
            for name, sources, _ in rows if name in top
        )  # fmt: skip
        in_pool = sum(drop in sources for _, rows in days for _, sources, _ in rows)
        out["ablations"][drop] = {
            "overlap": statistics.fmean(shares),
            "days_changed": statistics.fmean(changed),
            "days_order_changed": statistics.fmean(order_changed),
            "share_of_top": in_top / max(1, sum(map(len, tops))),
            "share_of_pool": in_pool / max(1, sum(len(rows) for _, rows in days)),
        }
    return out


# --- the intervals ------------------------------------------------------------------------


def interval(
    values: Sequence[float], length: int, bound: float, family: int
) -> dict[str, Any]:
    """``momentum_gap.interval`` at 95 %, and the same error at 95 % over
    ``family`` conclusions together (Bonferroni): ``joint_*``, the one a
    conclusion reads, and the days it would need at ``bound``."""

    out = mg.interval(values, length, bound)
    if "error" not in out:
        return out
    df = out["blocks"] - 1
    critical = nd.t_quantile(1 - mg.ALPHA / (2 * family), df)
    detectable = (critical + nd.t_quantile(mg.POWER, df)) * out["error"]
    out.update(
        joint_low=out["mean"] - critical * out["error"],
        joint_high=out["mean"] + critical * out["error"],
        joint_detectable=detectable,
        joint_days_needed=math.ceil(len(values) * (detectable / bound) ** 2),
    )
    return out


def intervals(values: Sequence[float], hold: int, bound: float, family: int):
    return {
        "main": interval(values, mg.block_length(hold), bound, family),
        "wide": interval(values, mg.WIDE_BLOCK, bound, family),
    }


def large(both: Mapping[str, Any], bound: float) -> bool:
    """Told apart from 0 over the whole family, with both block lengths, and
    at least ``bound``."""

    return all(
        "joint_low" in one
        and (one["joint_low"] > 0 or one["joint_high"] < 0)
        and abs(one["mean"]) >= bound
        for one in both.values()
    )


def small(both: Mapping[str, Any], bound: float) -> bool:
    """The family's interval inside the bounds with both block lengths.  Not
    #1896's 95 %: with 11 conclusions a wrong 「可以排除」 would then come up
    to 24 % of the time (``DECISION``)."""

    return all(
        "joint_low" in one and -bound < one["joint_low"] and one["joint_high"] < bound
        for one in both.values()
    )


def conclude(explore: Mapping[str, Any], used: Mapping[str, Any], bound: float) -> str:
    """First match from the top; the used segment alone never decides."""

    mean = explore["main"]["mean"]
    if large(explore, bound) and mean * used["main"]["mean"] > 0:
        return "carries" if mean > 0 else "drags"
    if small(explore, bound) and not large(used, bound):
        return "small"
    return "unclear"


# --- the ablations of one cell --------------------------------------------------------------


def judged(overlaps: Mapping[str, Any], pool: str) -> list[str]:
    """The ablations whose return is computed: the explore segment's top 5
    keeps less than ``SAME_TOP`` of its names."""

    found = overlaps["explore"][pool]["ablations"]
    return [drop for drop in ablations(pool) if found[drop]["overlap"] < SAME_TOP]


def mean_series(series: Sequence[Sequence[float]]) -> list[float]:
    if len(series) == 1:
        return list(series[0])
    return [statistics.fmean(values) for values in zip(*series, strict=True)]


def stored_daily(path: Path) -> dict[str, list[Any]]:
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    return {
        name: [row[name] if name == "date" else float(row[name]) for row in rows]
        for name in rows[0]
    }


def against_1875(
    traded: Mapping[str, mb.Traded],
    gone: Mapping[str, int],
    dates: Sequence[date],
    first: int,
    expected: Mapping[str, Any],
) -> list[str]:
    """Where the list or its pool differs from #1875's cell."""

    mine, theirs = {}, {}
    for name in ("list", "pool"):
        block = mb.method_block(traded[name], gone[name], name != "pool", {})
        block["windows"] = mb.window_trades(traded[name], dates, first)
        mine[name] = {key: block[key] for key in mg.CHECKED}
        theirs[name] = {key: expected["methods"][name][key] for key in mg.CHECKED}
    return ec.differing(mine, theirs)


def cell_of(
    market,
    days: Sequence[bb.Day],
    ranks: Sequence[Sequence[Any]],
    statuses: Mapping[int, str],
    end: int,
    regimes_at: Mapping[date, str],
    pool: str,
    hold: int,
    drops: Sequence[str],
    family: int,
    quote: Callable,
    expected: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, list[float]], list[date]]:
    """``expected``: #1697's ``grid`` cell, #1875's ``cell`` and #1896's
    ``daily`` series.  Any difference stops the run before an ablation."""

    panel = market.panel
    ended = bb.last_bars(panel, statuses)
    position = {day: k for k, day in enumerate(panel.sessions)}
    span = bb.variant_span([position[item.day] for item in days], end, hold)
    if span is None:
        raise AblationError(f"no list date of {pool} is sold in the segment")
    kept, first, last = span
    dates = panel.sessions[first : last + 1]
    where = f"{pool} K={hold}"
    part = bb.baseline(market, days, statuses, end, regimes_at, holds={pool: (hold,)})
    grid = ec.grid_cell(part, days, pool, hold, panel, ended, end)
    problems = ec.differing(json.loads(json.dumps(grid)), expected["grid"])
    if problems:
        raise AblationError(f"{where}: not #1697's cell: {problems[:10]}")

    ranked = {position[day]: (day, rows) for day, rows in each_day(ranks, pool)}

    def picks(drop: str | None, draw: int = 0) -> dict[int, list[int]]:
        names = {s + 1: reorder(ranked[s][1], ranked[s][0], drop, draw) for s in kept}
        return bb.tradable_picks(names, ended, Counter())

    whole = picks(None)
    traded = {
        "list": mb.trade(whole, quote, first, last, hold, TOP),
        "pool": mb.trade(whole, quote, first, last, hold, None),
    }
    gone = {
        name: sum(
            hg.due_names([row[0] for row in ranked[s][1]], s + 1, ended, top)[1]
            for s in kept
        )
        for name, top in (("list", TOP), ("pool", None))
    }
    problems = against_1875(traded, gone, dates, first, expected["cell"])
    if problems:
        raise AblationError(f"{where}: not #1875's cell: {problems[:10]}")
    perfect = mg.ideal(quote)

    def ideal(names, top):
        return mg.costless_returns(names, perfect, first, last, hold, top)

    series = {
        "list_net": traded["list"].returns["net"],
        "pool_net": traded["pool"].returns["net"],
        "list_top": ideal(whole, TOP),
        "list_candidates": ideal(whole, None),
    }
    theirs = expected["daily"]
    mine = {**series, "date": [day.isoformat() for day in dates],
            "list_filled": traded["list"].returns["gross"],
            "list_candidates_filled": traded["pool"].returns["gross"]}  # fmt: skip
    for name in ("date", "list_net", "list_filled", "list_top", "list_candidates",
                 "list_candidates_filled"):  # fmt: skip
        if mine[name] != theirs[name]:
            raise AblationError(f"{where}: {name} is not #1896's")

    bound = mg.MEANINGFUL / hold

    def difference(a: str, b: str) -> list[float]:
        return [x - y for x, y in zip(series[a], series[b], strict=True)]

    blocks = {}
    for drop in drops:
        orders = [picks(drop, draw) for draw in range(draws(drop))]
        nets = [
            pr.daily_returns(pr.simulate(o, quote, first, last, hold, TOP).equity)
            for o in orders
        ]
        series[f"{drop}_net"] = mean_series(nets)
        series[f"{drop}_top"] = mean_series([ideal(o, TOP) for o in orders])
        spread = [
            statistics.fmean(series["list_net"]) - statistics.fmean(one) for one in nets
        ]
        blocks[drop] = {
            "net": intervals(
                difference("list_net", f"{drop}_net"), hold, bound, family
            ),
            "ideal": intervals(
                difference("list_top", f"{drop}_top"), hold, bound, family
            ),
            "draws": len(orders),
            "draw_low": min(spread),
            "draw_high": max(spread),
            "windows": mb.paired(series["list_net"], series[f"{drop}_net"], dates),
        }
    cell = {
        "pool": pool,
        "hold": hold,
        "first_session": dates[0].isoformat(),
        "last_session": dates[-1].isoformat(),
        "list_dates": len(kept),
        "bound": bound,
        "family": family,
        "rank": {
            "net": intervals(difference("list_net", "pool_net"), hold, bound, family),
            "ideal": intervals(
                difference("list_top", "list_candidates"), hold, bound, family
            ),
        },
        "ablations": blocks,
        "grid": grid,
    }
    return cell, series, dates


# --- the same batch, three holds -----------------------------------------------------------------


def valued(position, counts: Counter) -> float:
    """A trade's net return; one still locked in on the segment's last session
    is valued at its last close, costs taken: leaving it out would drop the
    limit-down ones."""

    if position.proceeds is None:
        counts["valued_at_the_end"] += 1
        return pr.sale_proceeds(position.units, position.mark) / position.cost - 1.0
    return bb.trade_return(position)


def apart(keys: Sequence[tuple[int, int]], sessions: int) -> list[bool]:
    """Of the buys (session, name) in order, those not within ``sessions`` of
    the last one kept of the name: the same buys for every hold."""

    last: dict[int, int] = {}
    out = []
    for bought, name in keys:
        keep = name not in last or bought >= last[name] + sessions
        if keep:
            last[name] = bought
        out.append(keep)
    return out


def index_return(panel: lib.Panel, start: int, stop: int) -> float:
    """TAIEX from the close of session ``start`` to that of ``stop``."""

    days = panel.sessions
    return panel.index_close[days[stop]] / panel.index_close[days[start]] - 1.0


def batch_of(
    market,
    days: Sequence[bb.Day],
    statuses: Mapping[int, str],
    end: int,
    quote: Callable,
) -> tuple[dict[str, Any], list[list[Any]]]:
    """The short pool's top 5 of the list dates whose 20th session is in the
    segment, bought once and sold after 5, 10 and 20 sessions."""

    panel, pool, longest = market.panel, "short_pool", max(HOLDS)
    ended = bb.last_bars(panel, statuses)
    position = {day: k for k, day in enumerate(panel.sessions)}
    names = {position[d.day]: bb.selected_ids(d.short) for d in days}
    span = bb.variant_span(list(names), end, longest)
    if span is None:
        raise AblationError("no list date holds 20 sessions in the segment")
    kept, first, _ = span
    picks = bb.tradable_picks({s + 1: names[s] for s in kept}, ended, Counter())
    gone = sum(hg.due_names(names[s], s + 1, ended, TOP)[1] for s in kept)
    # One calendar for the three: the last of the 5-session trades is sold.
    calendar = kept[-1] + min(HOLDS) - first + 1
    taiex = [index_return(panel, s - 1, s) for s in range(first, first + calendar)]
    buys, table, holds = None, {}, {}
    for hold in HOLDS:
        done = pr.simulate(picks, quote, first, end, hold, TOP)
        everyone = pr.simulate(picks, quote, first, end, hold, None)
        keys = [(p.bought, p.instrument_id) for p in done.positions]
        if buys is None:
            buys = keys
        if keys != buys:
            raise AblationError(f"K={hold}: not the same buys")
        counts: Counter = Counter(done.counts)
        returns = [valued(p, counts) for p in done.positions]
        for key, value in zip(keys, returns):
            table.setdefault(key, {})[hold] = value
        ignored: Counter = Counter()
        by_date: dict[int, list[float]] = {}
        for p in everyone.positions:
            by_date.setdefault(p.bought, []).append(valued(p, ignored))
        against = {s: statistics.fmean(v) for s, v in by_date.items()}
        # The engine's costs are one factor of every trade (``mb.trade`` checks it).
        gross = statistics.fmean((1 + v) / mb.cost_factor() - 1 for v in returns)
        net = statistics.fmean(returns)
        first_only = [
            value for value, keep in zip(returns, apart(keys, longest)) if keep
        ]
        mine: dict[int, list[float]] = {}
        for (bought, _), value in zip(keys, returns):
            mine.setdefault(bought, []).append(value)
        daily = {s: statistics.fmean(v) for s, v in mine.items()}
        less_pool = [daily[s] - against[s] for s in sorted(daily)]
        less_taiex = [
            daily[s] - index_return(panel, s - 1, s + hold - 1) for s in sorted(daily)
        ]
        curve = pr.daily_returns(done.equity)[:calendar]
        pool_curve = pr.daily_returns(everyone.equity)[:calendar]
        bound = mg.MEANINGFUL
        holds[hold] = {
            "raw_list_dates": len(names),
            "not_due": sum(s + hold > end for s in names),
            "left_out_for_the_batch": sum(s + hold <= end for s in names) - len(kept),
            "due": len(keys) + gone + counts["limit_up"] + counts["not_tradable"],
            "bought": len(keys),
            "limit_up": counts["limit_up"],
            "not_tradable": counts["not_tradable"],
            "gone_before_buy": gone,
            "delayed": sum(p.how == "delayed" for p in done.positions),
            "sold_after_the_last_bar": sum(
                p.sold is not None
                and p.instrument_id in ended
                and p.sold > ended[p.instrument_id][0]
                for p in done.positions
            ),
            "valued_at_the_end": counts["valued_at_the_end"],
            "independent": len(kept) // hold,
            "every": bb.trade_block(returns),
            "per_session": {
                "gross": gross / hold,
                "cost": (gross - net) / hold,
                "net": net / hold,
            },
            "apart": bb.trade_block(first_only),
            "less_pool": intervals(less_pool, longest, bound, 1),
            "less_taiex": intervals(less_taiex, longest, bound, 1),
            "portfolio": {
                "daily_mean": statistics.fmean(curve),
                "max_drawdown": pr.max_drawdown(curve),
                "less_pool": statistics.fmean(
                    a - b for a, b in zip(curve, pool_curve, strict=True)
                ),
                "less_taiex": statistics.fmean(
                    a - b for a, b in zip(curve, taiex, strict=True)
                ),
            },
        }
    rows = [
        [panel.sessions[bought - 1].isoformat(), name, *(found[k] for k in HOLDS)]
        for (bought, name), found in table.items()
    ]
    by_day: dict[str, list[list[float]]] = {}
    for day, _, *values in rows:
        by_day.setdefault(day, []).append(values)
    base, factor = min(HOLDS), mb.cost_factor()
    paired = {}
    for at, hold in enumerate(HOLDS):
        if hold == base:
            continue
        # Per session held.  A longer hold pays its round trip less often: that
        # part is no better choice of stocks, so it is kept apart.
        gaps: dict[str, list[float]] = {"gross": [], "cost": [], "net": []}
        for values in by_day.values():
            net = statistics.fmean(v[at] / hold - v[0] / base for v in values)
            gross = statistics.fmean(
                ((1 + v[at]) / factor - 1) / hold - ((1 + v[0]) / factor - 1) / base
                for v in values
            )
            gaps["gross"].append(gross)
            gaps["cost"].append(net - gross)
            gaps["net"].append(net)
        paired[str(hold)] = {
            name: intervals(found, longest, mg.MEANINGFUL / base, 1)
            for name, found in gaps.items()
        }
    return {
        "pool": pool,
        "list_dates": len(kept),
        "first_list_date": panel.sessions[kept[0]].isoformat(),
        "last_list_date": panel.sessions[kept[-1]].isoformat(),
        "calendar_sessions": calendar,
        "holds": {str(hold): block for hold, block in holds.items()},
        "per_session_less_5": paired,
    }, rows


# --- the definitions --------------------------------------------------------------------------------


def definitions() -> dict[str, Any]:
    own = [
        strength, neutral, reorder, ablations, draws, rows_of, rebuilt_ranks,
        overlap_block, interval, intervals, large, small, conclude, judged, mean_series,
        against_1875, cell_of, valued, apart, index_return, batch_of, verdicts,
    ]  # fmt: skip
    return {
        "version": VERSION,
        "design": DESIGN,
        "proposal": PROPOSAL,
        "decision": DECISION,
        "sources": {pool: list(names) for pool, names in SOURCES.items()},
        "draws": DRAWS,
        "same_top": SAME_TOP,
        "notes": list(NOTES),
        "momentum_gap": mg.definitions_sha256(),
        "code": {
            f.__qualname__: hashlib.sha256(
                inspect.getsource(f).encode("utf-8")
            ).hexdigest()
            for f in own
        },
    }


def definitions_sha256() -> str:
    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- the run ---------------------------------------------------------------------------------------------


def run(
    db: Path,
    out: Path,
    lists: Path,
    evidence: Mapping[str, Path],
    segments: Sequence[str] = SEGMENTS,
    pools: Sequence[str] = tuple(MAIN),
    holds: Sequence[int] = HOLDS,
    first_t: date = bb.FIRST_T,
    ranks_only: bool = False,
    jobs: int = 1,
    progress: Callable[[str], None] = lambda text: None,
) -> dict[tuple[str, str, int], dict[str, Any]]:
    """``evidence``: the folders of #1697, #1875 and #1896."""

    timings, started = {}, time.monotonic()
    tick = started
    names = [f"{s}-{p}-K{k}" for s in segments for p in pools for k in holds]
    source: dict[str, Any] = {"lists_1842_sha256": mb.verify_lists(lists)}
    if not ranks_only:
        source.update(
            evidence_1697_sha256=hp.verify_inputs(evidence["1697"]),
            evidence_1875_sha256=mg.verify_1875(
                evidence["1875"], [f"run1/cells/{name}.json" for name in names]
            ),
            evidence_1896_sha256=mg.verify_1875(
                evidence["1896"], [f"run1/daily/{name}.csv" for name in names]
            ),
        )
    copy = pr.copy_facts(db)
    source.update(
        latest=copy["latest"],
        alembic=copy["alembic"],
        first_t=first_t.isoformat(),
        definitions_sha256=definitions_sha256(),
        tool_commit=lib._load("explore_research").tool_commit(),
    )
    market, statuses = ec.load_market(db, out, first_t)
    panel = market.panel
    timings["load_market"] = time.monotonic() - tick
    ranks, overlaps, listed = {}, {}, {}
    for segment in segments:
        tick = time.monotonic()
        stored = ec.read_json(lists / mb.LISTS / f"{segment}.json")["days"]
        listed[segment] = mb.days_of(stored, segment)
        ranks[segment] = []
        for part in spread(
            lambda at: rebuilt_ranks(panel, db, stored[at * CHUNK : (at + 1) * CHUNK]),
            math.ceil(len(stored) / CHUNK),
            jobs,
        ):
            ranks[segment] += part
            progress(f"ranks {segment} {len(ranks[segment])}/{len(stored)}")
        ec.write_json(out / "ranks" / f"{segment}.json", {"days": ranks[segment]})
        overlaps[segment] = {p: overlap_block(ranks[segment], p) for p in MAIN}
        timings[f"ranks-{segment}"] = time.monotonic() - tick
    ec.write_json(out / "overlap.json", overlaps)
    if ranks_only:
        return {}
    # Which ablations are computed is the explore segment's overlap, so a run
    # of the used segment alone computes them all.
    chosen = {
        p: judged(overlaps, p) if "explore" in overlaps else list(ablations(p))
        for p in MAIN
    }
    family = max(1, sum(map(len, chosen.values())))
    regimes_at = bb.regimes_by_day(panel)
    grids = ec.read_json(evidence["1697"] / "run" / "tables.json")["segments"]
    cells, batches = {}, {}
    for segment in segments:
        end = bb.segment_end(
            panel.sessions, next(s for s in bb.SEGMENTS if s.key == segment)
        )
        asked = bb.exit_quote(market, bb.last_bars(panel, statuses))
        wanted = [(pool, hold) for pool in pools for hold in holds]

        def one(at: int):
            pool, hold = wanted[at]
            name = f"{segment}-{pool}-K{hold}"
            expected = {
                "grid": grids[segment]["pools"][pool][str(hold)],
                "cell": ec.read_json(
                    evidence["1875"] / "run1" / "cells" / f"{name}.json"
                ),
                "daily": stored_daily(
                    evidence["1896"] / "run1" / "daily" / f"{name}.csv"
                ),
            }
            return cell_of(
                market, listed[segment], ranks[segment], statuses, end, regimes_at,
                pool, hold, chosen[pool], family, mg.remembered(asked), expected,
            )  # fmt: skip

        tick = time.monotonic()
        for (pool, hold), (cell, series, dates) in zip(
            wanted, spread(one, len(wanted), jobs)
        ):
            name = f"{segment}-{pool}-K{hold}"
            cells[segment, pool, hold] = {"source": source, "segment": segment, **cell}
            ec.write_json(out / "cells" / f"{name}.json", cells[segment, pool, hold])
            mg.write_rows(
                out / "daily" / f"{name}.csv",
                ["date", *series],
                [[d.isoformat(), *v] for d, *v in zip(dates, *series.values())],
            )
            progress(f"{name}: written")
        timings[f"cells-{segment}"] = time.monotonic() - tick
        if "short_pool" in pools:
            batch, rows = batch_of(
                market, listed[segment], statuses, end, mg.remembered(asked)
            )
            batches[segment] = {"source": source, "segment": segment, **batch}
            ec.write_json(out / "batch" / f"{segment}.json", batches[segment])
            mg.write_rows(
                out / "batch" / f"{segment}.csv",
                ["list_date", "instrument_id", *(f"net_{k}" for k in HOLDS)],
                rows,
            )
    if len(cells) == len(SEGMENTS) * len(MAIN) * len(HOLDS):
        write_report(out, cells, batches, overlaps, chosen, source)
    ec.write_json(out / "timings.json", {k: round(v, 1) for k, v in timings.items()})
    return cells


# --- the report ------------------------------------------------------------------------------------------

NAMES = {
    "volume_up": "放量紅 K",
    "breakout20": "20 日突破",
    "chips_top20": "法人買超前 20",
    "mops_event": "重大訊息",
    "revenue": "月營收",
    "chips": "法人買超前 30",
    "volume": "爆量紅 K",
    "near_high_240": "近 240 日高點",
    "limit": "漲停級漲幅",
    "gap": "跳空未補",
    MOVE: "5 日報酬",
}
RESULTS = {
    "carries": "有貢獻，分得出而且夠大",
    "drags": "是扣分，分得出而且夠大",
    "small": "可以排除有意義的差距",
    "unclear": "分不出來",
    "same_top": "前 5 名幾乎不變，不算報酬",
}


def verdicts(cells, overlaps, chosen: Mapping[str, Sequence[str]]):
    out = []
    for pool, hold in MAIN.items():
        explore, used = (cells[s, pool, hold] for s in SEGMENTS)
        bound = mg.MEANINGFUL / hold
        for drop in ablations(pool):
            row = {
                "pool": pool,
                "hold": hold,
                "drop": drop,
                "overlap": {
                    s: overlaps[s][pool]["ablations"][drop]["overlap"] for s in SEGMENTS
                },
                "result": "same_top",
            }
            if drop in chosen[pool]:
                one, other = (c["ablations"][drop]["net"] for c in (explore, used))
                row.update(
                    result=conclude(one, other, bound),
                    ideal=conclude(
                        explore["ablations"][drop]["ideal"],
                        used["ablations"][drop]["ideal"],
                        bound,
                    ),
                    days=one["main"]["days"],
                    days_needed=one["main"].get("joint_days_needed"),
                )
            out.append(row)
    return out


def _daily(value: float | None) -> str:
    return mg._daily(value)


def _range(one: Mapping[str, Any], prefix: str = "", text=_daily) -> str:
    return mg._range(one, text, (f"{prefix}low", f"{prefix}high"))


def _plain(value: float | None) -> str:
    return _daily(value).lstrip("+")


def verdict_table(found) -> list[str]:
    rows = [
        [hp.POOLS[v["pool"]], v["hold"], NAMES[v["drop"]],
         *(ec._pct(v["overlap"][s], 1) for s in SEGMENTS), RESULTS[v["result"]],
         RESULTS[v["ideal"]] if "ideal" in v else "—",
         v.get("days", "—"), v.get("days_needed") or "—"]
        for v in found
    ]  # fmt: skip
    return hp.table(
        ["池", "主看 K", "拿掉", "前 5 名重疊（探索段）", "前 5 名重疊（已用段）", "結論",
         "理想成交、不扣成本（只描述）", "探索段天數", "要多少交易日"],
        rows,
    )  # fmt: skip


def ablation_table(cells, kind: str) -> list[str]:
    rows = []
    for cell in cells:
        lines = [("（前 5 名 − 同池）", cell["rank"])]
        lines += [(NAMES[d], b) for d, b in cell["ablations"].items()]
        for label, block in lines:
            main, wide = block[kind]["main"], block[kind]["wide"]
            rows.append(
                [*mb.head(cell), label, main["days"], _daily(main["mean"]),
                 _range(main), _range(wide), _range(main, "joint_"),
                 _range(wide, "joint_"), _plain(main.get("detectable")),
                 _plain(main.get("joint_detectable")), _plain(cell["bound"]),
                 main.get("joint_days_needed", "—")]
            )  # fmt: skip
    return hp.table(
        ["段", "池", "K", "拿掉", "天數", "現行 − 拿掉後，每日平均", "95% 區間",
         "95% 區間（60 日區塊）", "校正後區間", "校正後區間（60 日區塊）",
         "最小可偵測差距", "最小可偵測差距（校正後）", "界線", "要多少交易日"],
        rows,
    )  # fmt: skip


def draw_table(cells) -> list[str]:
    rows = [
        [*mb.head(cell), block["draws"], _daily(block["net"]["main"]["mean"]),
         _daily(block["draw_low"]), _daily(block["draw_high"])]
        for cell in cells
        for drop, block in cell["ablations"].items()
        if drop == MOVE
    ]  # fmt: skip
    return hp.table(
        ["段", "池", "K", "中性順序幾種", "平均", "最低的一種", "最高的一種"], rows
    )


def window_table(cells) -> list[str]:
    rows = [
        [*mb.head(cell), NAMES[drop], width, w["windows"],
         ec._points(w.get("median")), ec._points(w.get("worst")), w.get("wins", "—"),
         "樣本不足" if w["thin"] else ""]
        for cell in cells
        if cell["hold"] == MAIN[cell["pool"]]
        for drop, block in cell["ablations"].items()
        for width, w in block["windows"].items()
    ]  # fmt: skip
    return hp.table(
        ["段", "池", "K", "拿掉", "窗", "不重疊的窗", "中位數", "最差", "贏幾窗", "註"],
        rows,
    )


def overlap_table(overlaps) -> list[str]:
    rows = [
        [hp.SEGMENTS[s], hp.POOLS[pool], NAMES[drop], ec._pct(b["overlap"], 1),
         ec._pct(b["days_changed"], 1), ec._pct(b["days_order_changed"], 1),
         *("—" if drop == MOVE else ec._pct(b[key], 1)
           for key in ("share_of_top", "share_of_pool"))]
        for s in SEGMENTS
        for pool in MAIN
        for drop, b in overlaps[s][pool]["ablations"].items()
    ]  # fmt: skip
    return hp.table(
        ["段", "池", "拿掉", "前 5 名重疊", "前 5 名有變的天數", "名次有變的天數",
         "前 5 名裡有這個來源", "池裡有這個來源"],
        rows,
    )  # fmt: skip


def batch_tables(batches) -> dict[str, list[str]]:
    trades, dates, left, gaps = [], [], [], []
    for segment in SEGMENTS:
        batch = batches[segment]
        for hold, b in batch["holds"].items():
            head = [hp.SEGMENTS[segment], f"{hold}{'（主看）' if hold == '5' else ''}"]
            e, a, p = b["every"], b["apart"], b["portfolio"]
            k, c = int(hold), b["per_session"]
            split = (c["gross"], -c["cost"], c["net"])
            trades.append(
                [*head, e["trades"], ec._pct(e["expectancy"]),
                 *(_daily(s) for s in split), ec._pct(e["win_rate"], 1),
                 ec._pct(e["tail_p05"]), ec._pct(e["tail_mean"]), a["trades"],
                 ec._pct(a["expectancy"]), _daily(a["expectancy"] / k),
                 ec._pct(a["win_rate"], 1), ec._pct(a["tail_p05"]),
                 b["independent"]]
            )  # fmt: skip
            row = [*head]
            for key in ("less_pool", "less_taiex"):
                m = b[key]["main"]
                row += [ec._points(m["mean"]), _range(m, text=ec._points),
                        _daily(m["mean"] / k)]  # fmt: skip
            dates.append(
                [*row, _daily(p["daily_mean"]), _daily(p["less_pool"]),
                 _daily(p["less_taiex"]), ec._pct(p["max_drawdown"])]
            )  # fmt: skip
            left.append(
                [*head, b["raw_list_dates"], b["not_due"], b["left_out_for_the_batch"],
                 batch["list_dates"], b["due"], b["limit_up"], b["not_tradable"],
                 b["gone_before_buy"], b["bought"], b["delayed"],
                 b["sold_after_the_last_bar"], b["valued_at_the_end"]]
            )  # fmt: skip
        parts = {"gross": "扣成本前的差", "cost": "成本的差", "net": "扣成本後的差"}
        for hold, found in batch["per_session_less_5"].items():
            for name, label in parts.items():
                main, wide = found[name]["main"], found[name]["wide"]
                gaps.append(
                    [hp.SEGMENTS[segment], f"{hold} − 5", label, main["days"],
                     _daily(main["mean"]), _range(main), _range(wide),
                     _plain(main.get("detectable"))]
                )  # fmt: skip
    return {
        "同一批：每筆淨報酬": hp.table(
            ["段", "K", "筆數", "每筆淨報酬", "每持有一日：扣成本前", "成本",
             "扣成本後", "勝率", "尾損 p05",
             "最差 5% 平均", "不重疊筆數", "每筆淨報酬（不重疊）", "÷ K（不重疊）",
             "勝率（不重疊）", "尾損 p05（不重疊）", "獨立樣本"],
            trades,
        ),
        "同一批：對同池、對加權指數與組合": hp.table(
            ["段", "K", "對同池（每筆，百分點）", "95% 區間", "÷ K", "對加權指數（每筆，百分點）",
             "95% 區間", "÷ K", "組合每日報酬", "組合對同池（每日）", "組合對加權指數（每日）",
             "組合最大回撤"],
            dates,
        ),
        "同一批：每持有一日的報酬差（百分點）": hp.table(
            ["段", "K", "哪一部分", "名單日", "平均", "95% 區間（40 日區塊）",
             "95% 區間（60 日區塊）", "最小可偵測差距"],
            gaps,
        ),
        "同一批：排除幾筆": hp.table(
            ["段", "K", "名單日", "自己還沒到期", "為了同一批而不用", "共同名單日", "應買",
             "鎖漲停", "停牌或沒有日線", "已下市", "買進", "延後賣", "下市後以最後收盤賣",
             "段末還賣不掉、以最後收盤計價"],
            left,
        ),
    }  # fmt: skip


def every_table(cells) -> list[str]:
    """#1697's cells as they are (first buys only), checked against it."""

    rows = []
    for cell in cells:
        top = cell["grid"]["top5"]
        a = top["all"]
        rows.append(
            [*mb.head(cell), top["list_dates"], top["samples"]["independent"],
             top["fills"]["bought"], a["trades"], ec._pct(a["expectancy"]),
             ec._pct(a["win_rate"], 1), ec._pct(a["tail_p05"]),
             ec._pct(a["max_drawdown"]), _daily(a["daily_mean"]),
             _daily(a["vs_pool"]["daily_mean"]), f"{a['vs_pool']['t']:.2f}",
             _daily(a["vs_taiex"]["daily_mean"]), f"{a['vs_taiex']['t']:.2f}"]
        )  # fmt: skip
    return hp.table(
        ["段", "池", "K", "名單日", "獨立樣本", "買進", "第一筆的筆數", "淨期望", "勝率",
         "尾損 p05", "最大回撤", "組合每日報酬", "對同池（每日）", "t",
         "對加權指數（每日）", "t"],
        rows,
    )  # fmt: skip


def write_report(out: Path, cells, batches, overlaps, chosen, source) -> None:
    ordered = [cells[s, p, k] for s in SEGMENTS for p in MAIN for k in HOLDS]
    found = verdicts(cells, overlaps, chosen)
    ec.write_json(out / "verdict.json", {"source": source, "ablations": found})
    family = ordered[0]["family"]
    sections = {
        "結論（條件事先寫死）": verdict_table(found),
        "前 5 名重疊（不看報酬）": overlap_table(overlaps),
        "拿掉一項：實際成交、扣成本，每日（百分點）": ablation_table(ordered, "net"),
        "拿掉一項：理想成交、不扣成本，每日（百分點）": ablation_table(
            ordered, "ideal"
        ),
        "拿掉 5 日報酬：不同中性順序的範圍（每日，百分點）": draw_table(ordered),
        "拿掉一項：60／120 日窗的複利報酬差（百分點，只描述）": window_table(ordered),
        **batch_tables(batches),
        "各自全部的樣本（和 #1697、#1875、#1896 核對相同）": every_table(ordered),
    }
    lines = [
        f"# 名次拆解（{TOOL} 第 {VERSION} 版，#{DESIGN}）",
        "",
        f"**{LABEL}。**",
        "",
        f"- 定義：[草案]({PROPOSAL})、[決定]({DECISION})",
        f"- `tool_commit` `{source['tool_commit']}`；`definitions_sha256` "
        f"`{source['definitions_sha256']}`",
        f"- 研究 DB：最新交易日 {source['latest']}，alembic `{source['alembic']}`；"
        "驗證段沒有輸出",
        f"- 校正後區間：{family} 個結論一起 95%（Bonferroni）",
        *(f"- {note}" for note in NOTES),
        "",
    ]
    for title, table in sections.items():
        lines += [f"## {title}", "", *table, ""]
    (out / "summary.md").write_text("\n".join(lines), encoding="utf-8")


# --- the command line --- --------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"{TOOL}.py", description=__doc__)
    parser.add_argument("--db", required=True, help="the research DB (read only)")
    parser.add_argument("--out", required=True, help="a new directory")
    parser.add_argument("--lists", required=True, help="evidence/1842 (read only)")
    parser.add_argument(
        "--evidence", help="the folder of 1697/, 1875/ and 1896/ (read only)"
    )
    parser.add_argument("--ranks", action="store_true", help="the first step only")
    parser.add_argument("--segment", choices=SEGMENTS, action="append")
    parser.add_argument("--pool", choices=tuple(MAIN), action="append")
    parser.add_argument("--hold", type=int, choices=HOLDS, action="append")
    parser.add_argument("--first", type=date.fromisoformat, default=bb.FIRST_T)
    parser.add_argument("--jobs", type=int, choices=(1, 2, 3), default=1)
    parser.add_argument("--min-free-gb", type=float, default=bb.MIN_FREE_GB)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    if not args.ranks and not args.evidence:
        parser.error("--evidence is needed without --ranks")
    db, out = Path(args.db), Path(args.out)
    problems = lib._load("exit_research").refusals(db, args.min_free_gb)
    if problems:
        print(json.dumps({"refused": problems}))
        return 2
    evidence = {n: Path(args.evidence or ".") / n for n in ("1697", "1875", "1896")}
    try:
        for folder in (Path(args.lists), *(evidence.values() if args.evidence else ())):
            if out.resolve().is_relative_to(folder.resolve()):
                raise AblationError("--out is inside an evidence directory (read only)")
        if out.exists() and any(out.iterdir()):
            raise AblationError("--out is not empty; use a new one")
        out.mkdir(parents=True, exist_ok=True)
        with mb.reading(db):
            run(
                db, out, Path(args.lists), evidence, args.segment or SEGMENTS,
                args.pool or tuple(MAIN), args.hold or HOLDS, args.first, args.ranks, args.jobs,
                progress=lambda text: print(text, file=sys.stderr, flush=True),
            )  # fmt: skip
    except (AblationError, mb.MomentumError, mg.GapError, hp.PairedError) as error:
        print(json.dumps({"stopped": str(error)}, ensure_ascii=False))
        return 3
    print(json.dumps({"out": args.out}))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
