"""The rebuilt list less the simple momentum: too few days, or no difference?
(#1896, #1314 item 135)

只列不判: a description of two segments already seen, never a test.  Nothing
is registered and there is no option for the validation or reserve segments.

The definitions are docs/spec/backtest_data.md「動能差距」, fixed before any
interval was computed (``PROPOSAL``, ``DECISION``).  The lists, the momentum,
the trades and the costs are ``momentum_baseline``'s (#1875), and each cell
must reproduce ``evidence/1875`` before anything else of it is computed.

- **Blocks**: each side is a chain of portfolios on the same dates and money,
  ``CHAIN``: the pool's liquid universe, the side's own candidates, its top 5,
  the same top 5 really filled, and after costs.  A block is one step's daily
  return; the universe is shared, so the four differences add up to the list
  less the momentum on every day.
- **Intervals**: the mean daily difference, with the standard error of a
  circular block bootstrap (its closed form), Student's t over the blocks, and
  the difference detectable with ``POWER``; against ``MEANINGFUL`` ÷ K a day.
- **Band**: the stocks at 50–100 % of the pool's floor less those at
  100–200 %, each list date's equal-weight net trade.  It alone decides
  whether #1314's item 137 is opened.

Every daily series is written (``daily/``, ``band/``), so an interval can be
redone without the database.  ``--out`` must be new.  The outputs carry no
clock (``timings.json`` apart), so a rerun is byte-identical.  Read only,
refused as ``backtest_baseline``.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import inspect
import json
import math
import random
import statistics
import sys
import time
from array import array
from collections import Counter
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backtest_baseline as bb  # noqa: E402
import entry_compare as ec  # noqa: E402
import evidence_lib as lib  # noqa: E402
import hold_grid as hg  # noqa: E402
import hold_paired as hp  # noqa: E402
import momentum_baseline as mb  # noqa: E402
import news_direction as nd  # noqa: E402
import portfolio_research as pr  # noqa: E402

VERSION = 1
DESIGN = "1896"
TOOL = "momentum_gap"
_ISSUE = "https://github.com/YiCheng0608/stock-lab/issues/1896#issuecomment-"
PROPOSAL = _ISSUE + "8058551836"
DECISION = _ISSUE + "8058589742"
LABEL = mb.LABEL
HOLDS, MAIN, SEGMENTS, TOP = mb.HOLDS, mb.MAIN, mb.SEGMENTS, mb.TOP

ALPHA = 0.05  # two-sided
POWER = 0.80
MEANINGFUL = 0.0034  # a trade: half of the 68.5 bps round trip
WIDE_BLOCK = 60
RESAMPLES = 10_000
SEED = 1896
TOLERANCE = 1e-12
OUTSIDE = (0.5, 1.0)  # × the pool's floor, the lower bound included
INSIDE = (1.0, 2.0)
PARTICIPATION = 0.01  # of the 20-session mean volume
SESSIONS_A_YEAR = 245  # the explore segment: 1,242 sessions in 5.07 years
NOTES = (
    "「分不出來」是樣本不夠，不等於兩者一樣好。",
    "12 格 × 4 塊有 48 個區間，碰巧不含 0 的平均會有 2～3 個；"
    "結論只提主看 K 的四塊，其他格只放表裡。",
    "鄰近帶兩側都用單邊 5 bps 的滑價，但量少的股票實際滑價通常較大，"
    "所以這個差偏向對門檻外有利。",
)

SIDES = ("list", "momentum")
# side's step -> (what it is less what came before)
BLOCKS = ("screen", "rank", "fill", "cost")
CHAIN = ("universe", "candidates", "top", "filled", "net")
CHECKED = (
    "fills", "first", "every", "net", "gross", "invested", "turnover", "windows",
)  # fmt: skip


class GapError(Exception):
    """The run does not hold what the definitions promise."""


# --- the intervals --------------------------------------------------------------------


def block_length(hold: int) -> int:
    return max(20, 2 * hold)


def circular_sums(values: Sequence[float], length: int) -> list[float]:
    """The sum of ``length`` values from each start, going round the end."""

    total = [0.0]
    for value in [*values, *values[: length - 1]]:
        total.append(total[-1] + value)
    return [total[k + length] - total[k] for k in range(len(values))]


def block_error(values: Sequence[float], length: int) -> float | None:
    """The standard error of the mean over infinitely many circular block
    resamples, × √(b ÷ (b − 1)) for the ``b`` blocks the series holds."""

    days, blocks = len(values), len(values) // length
    if blocks < 2:
        return None
    mean = statistics.fmean(values)
    spread = statistics.fmean(
        (total / length - mean) ** 2 for total in circular_sums(values, length)
    )
    return math.sqrt(spread * length / days * blocks / (blocks - 1))


def resampled(values: Sequence[float], length: int) -> tuple[float, float]:
    """The percentile interval of ``RESAMPLES`` circular block resamples; one
    seed, so every series of the same days draws the same dates."""

    days, whole = len(values), len(values) // length
    rest = days - whole * length
    full = circular_sums(values, length)
    part = circular_sums(values, rest) if rest else None
    rng = random.Random(SEED)
    means = []
    for _ in range(RESAMPLES):
        total = sum(full[int(rng.random() * days)] for _ in range(whole))
        if part is not None:
            total += part[int(rng.random() * days)]
        means.append(total / days)
    means.sort()
    cut = int(RESAMPLES * ALPHA / 2)
    return means[cut], means[-cut - 1]


def interval(
    values: Sequence[float], length: int, bound: float, resample: bool = False
) -> dict[str, Any]:
    """The mean, its interval, what is detectable and the days that would make
    ``bound`` detectable (the same spread assumed)."""

    out: dict[str, Any] = {
        "days": len(values),
        "block": length,
        "blocks": len(values) // length,
        "mean": statistics.fmean(values) if values else None,
    }
    error = block_error(values, length)
    if error is None:
        return {**out, "thin": True}
    df = out["blocks"] - 1
    critical = nd.t_quantile(1 - ALPHA / 2, df)
    detectable = (critical + nd.t_quantile(POWER, df)) * error
    out.update(
        error=error,
        low=out["mean"] - critical * error,
        high=out["mean"] + critical * error,
        detectable=detectable,
        days_needed=math.ceil(len(values) * (detectable / bound) ** 2),
    )
    if resample:
        out["resampled_low"], out["resampled_high"] = resampled(values, length)
    return out


def intervals(
    values: Sequence[float], hold: int, bound: float, resample: bool = False
) -> dict[str, Any]:
    return {
        "main": interval(values, block_length(hold), bound, resample),
        "wide": interval(values, WIDE_BLOCK, bound, resample),
    }


def large(both: Mapping[str, Any], bound: float) -> bool:
    """Told apart from 0 with both block lengths, and at least ``bound``."""

    return all(
        "low" in one and (one["low"] > 0 or one["high"] < 0) and abs(one["mean"]) >= bound
        for one in both.values()
    )  # fmt: skip


def small(both: Mapping[str, Any], bound: float) -> bool:
    return all(
        "low" in one and -bound < one["low"] and one["high"] < bound
        for one in both.values()
    )


def conclude(explore: Mapping[str, Any], used: Mapping[str, Any], bound: float) -> str:
    """The three conclusions, first match from the top.  The used segment
    alone never decides; it can only veto."""

    same_way = explore["main"]["mean"] * used["main"]["mean"] > 0
    if large(explore, bound) and same_way:
        return "large"
    if small(explore, bound) and not large(used, bound):
        return "small"
    return "unclear"


# --- the universes ---------------------------------------------------------------------


class Universe:
    """One list date's tradable stocks: a bar on each of the last 20 sessions
    to T (``backtest_baseline.liquid_of`` without a floor), their mean lots."""

    def __init__(self, panel: lib.Panel, taiex_days: Sequence[date], at: int):
        average_days, _ = mb.floors()
        self.day = taiex_days[at]
        sessions = bb.window_sessions(taiex_days, at, average_days)
        lots = bb.liquid_of(panel, sessions, average_days, 0.0)
        self.names = array("q", lots)
        self.lots = array("d", lots.values())

    def between(self, low: float, high: float = math.inf) -> list[int]:
        return [n for n, lots in zip(self.names, self.lots) if low <= lots < high]


def rankable(panel: lib.Panel, day: date, names: Sequence[int]) -> list[int]:
    return [n for n in names if mb.momentum_of(panel.series[n], day)[0] is not None]


# --- the quotes ------------------------------------------------------------------------


def remembered(quote: Callable) -> Callable:
    """``quote``, each instrument and session asked once."""

    known: dict[int, dict[int, Any]] = {}

    def ask(name: int, s: int):
        mine = known.setdefault(name, {})
        if s not in mine:
            mine[s] = quote(name, s)
        return mine[s]

    return ask


def ideal(quote: Callable) -> Callable:
    """Every session locked at a limit filled: at the open for a buy, at the
    close for a sale.  A suspended stock has no price and stays as it is."""

    def ask(name: int, s: int):
        found = quote(name, s)
        if found is None or not (found.locked_up or found.locked_down):
            return found
        return replace(found, locked_up=False, locked_down=False)

    return ask


# --- the chains of portfolios -------------------------------------------------------------


def costless_returns(picks, quote, first, last, hold, top) -> list[float]:
    with mb.costless():
        return pr.daily_returns(
            pr.simulate(picks, quote, first, last, hold, top).equity
        )


def blocks_of(series: Mapping[str, Sequence[float]]) -> dict[str, list[float]]:
    """The four blocks of each side, their differences and the total, by day;
    refuses a day on which they do not add up."""

    out: dict[str, list[float]] = {}
    for side in SIDES:
        steps = [series["universe"], *(series[f"{side}_{s}"] for s in CHAIN[1:])]
        for block, before, after in zip(BLOCKS, steps, steps[1:]):
            out[f"{side}_{block}"] = [a - b for b, a in zip(before, after, strict=True)]
    for block in BLOCKS:
        out[block] = [
            a - b for a, b in zip(out[f"list_{block}"], out[f"momentum_{block}"])
        ]
    out["total"] = [a - b for a, b in zip(series["list_net"], series["momentum_net"])]
    for total, *parts in zip(out["total"], *(out[block] for block in BLOCKS)):
        if abs(total - math.fsum(parts)) > TOLERANCE:
            raise GapError(f"the blocks do not add up: {total} {parts}")
    return out


def fill_first(series: Mapping[str, Sequence[float]]) -> dict[str, float]:
    """The mean blocks (list less momentum) with the fills taken first, on the
    universe: it is shared, so that block is 0 and its place in the main order
    goes to the other two."""

    def mean(side: str, after: str, before: str) -> float:
        return statistics.fmean(
            a - b for a, b in zip(series[f"{side}_{after}"], series[before])
        )

    screen = [mean(s, "candidates_filled", "universe_filled") for s in SIDES]
    rank = [mean(s, "filled", f"{s}_candidates_filled") for s in SIDES]
    return {
        "universe_fill": statistics.fmean(
            a - b for a, b in zip(series["universe_filled"], series["universe"])
        ),
        "screen": screen[0] - screen[1],
        "rank": rank[0] - rank[1],
    }


def by_year(
    series: Mapping[str, Sequence[float]],
    blocks: Mapping[str, Sequence[float]],
    dates: Sequence[date],
    whole: Mapping[int, int],
) -> list[dict[str, Any]]:
    """Each calendar year: the sums of the daily differences, and both sides'
    compounded returns.  ``whole``: the sessions the year has in the panel."""

    out = []
    for year in sorted({day.year for day in dates}):
        rows = [k for k, day in enumerate(dates) if day.year == year]
        out.append(
            {
                "year": year,
                "sessions": len(rows),
                "partial": len(rows) < whole[year],
                **{
                    name: math.fsum(blocks[name][k] for k in rows)
                    for name in ("total", *BLOCKS)
                },
                **{
                    f"{side}_return": ec.compounded(
                        [series[f"{side}_net"][k] for k in rows]
                    )
                    for side in SIDES
                },
            }
        )
    return out


# --- one trade of each name, for the band -----------------------------------------------------


def day_trades(
    names: Sequence[int], quote: Callable, buy: int, end: int, hold: int,
    ended: Mapping[int, tuple[int, float]],
) -> dict[str, Any]:  # fmt: skip
    """One list date's names bought in equal shares by the engine itself, sold
    on or after their K-th session.  The sessions between only mark the
    position to market, which no trade's return reads, so they are not asked."""

    due = buy + hold - 1
    counts: Counter = Counter()
    picks = bb.tradable_picks({buy: list(names)}, ended, counts)

    def ask(name: int, s: int):
        return quote(name, s) if s == buy or s >= due else None

    done = pr.simulate(picks, ask, buy, end, hold, None)
    counts.update(done.counts)
    returns = [bb.trade_return(p) for p in done.positions]
    closed = [value for value in returns if value is not None]
    counts["due"] = len(names)
    counts["sold_when_due"] = sum(p.how == "close" for p in done.positions)
    counts["delayed"] = sum(p.how == "delayed" for p in done.positions)
    return {"mean": statistics.fmean(closed) if closed else None, "counts": counts}


def breakeven_slippage(mean_net: float) -> float | None:
    """The one-way slippage at which the mean net return is 0, the fee and tax
    unchanged; None when it loses without any."""

    ratio = (1.0 + mean_net) / mb.cost_factor()
    left = (1.0 + pr.FEE) / ((1.0 - pr.FEE - pr.TAX) * ratio)
    slippage = (1.0 - left) / (1.0 + left)
    return slippage if slippage >= 0 else None


def capacity(market, item: Universe, names: Sequence[int]) -> list[float]:
    """What ``PARTICIPATION`` of the mean volume buys at T's raw close (NT$)."""

    lots = dict(zip(item.names, item.lots))
    out = []
    for name in names:
        close = market.raw[name][2][market.panel.series[name].position[item.day]]
        if close > 0:
            out.append(PARTICIPATION * lots[name] * lib.SHARES_PER_LOT * close)
    return out


def side_block(
    means: Sequence[float], counts: Mapping[str, int], money: Sequence[float]
) -> dict[str, Any]:
    quantile = lib.research_report().quantile
    bought = counts.get("bought", 0)
    mean = statistics.fmean(means) if means else None
    return {
        "mean": mean,
        **{
            key: counts.get(key, 0)
            for key in (
                "due", "bought", "limit_up", "not_tradable", "gone_before_buy",
                "sold_when_due", "delayed", "unsold", "limit_down", "sale_held",
            )
        },
        "buy_share": bought / counts["due"] if counts.get("due") else None,
        "sale_share": counts.get("sold_when_due", 0) / bought if bought else None,
        "capacity": {
            key: quantile(money, q) if money else None
            for key, q in (("median", 0.5), ("p25", 0.25), ("p10", 0.1))
        },
        "breakeven_slippage": None if mean is None else breakeven_slippage(mean),
    }  # fmt: skip


def band_cell(
    market, universes: Sequence[Universe], kept: Sequence[int], quote, end: int,
    ended, pool: str, hold: int, everything: dict,
) -> tuple[dict[str, Any], list[list[Any]]]:  # fmt: skip
    """The near band of one pool and K, and its rows by list date.  ``kept``:
    the session index of each list date; ``everything`` keeps the whole
    market's trades, the same for both pools."""

    floor = mb.floors()[1][pool]
    sides = {"outside": OUTSIDE, "inside": INSIDE}
    means: dict[str, list[float]] = {name: [] for name in sides}
    counts = {name: Counter() for name in sides}
    money: dict[str, list[float]] = {name: [] for name in sides}
    differences, reference, rows = [], [], []
    for item, at in zip(universes, kept, strict=True):
        found = {}
        for name, (low, high) in sides.items():
            names = item.between(low * floor, high * floor)
            got = day_trades(names, quote, at + 1, end, hold, ended)
            counts[name].update(got["counts"])
            money[name] += capacity(market, item, names)
            found[name] = got["mean"]
            if got["mean"] is not None:
                means[name].append(got["mean"])
        if at not in everything:
            everything[at] = day_trades(
                item.between(0.0), quote, at + 1, end, hold, ended
            )["mean"]
        liquid = day_trades(item.between(floor), quote, at + 1, end, hold, ended)
        if None not in found.values():
            differences.append(found["outside"] - found["inside"])
        if everything[at] is not None and liquid["mean"] is not None:
            reference.append(everything[at] - liquid["mean"])
        rows.append(
            [item.day.isoformat(), found["outside"], found["inside"],
             everything[at], liquid["mean"]]
        )  # fmt: skip
    return {
        "floor": floor,
        "list_dates": len(kept),
        "list_dates_without_a_side": len(kept) - len(differences),
        "difference": intervals(differences, hold, MEANINGFUL, resample=True),
        "sides": {n: side_block(means[n], counts[n], money[n]) for n in sides},
        "all_less_liquid": intervals(reference, hold, MEANINGFUL),
    }, rows


def item_137(cells: Mapping[tuple[str, int], Mapping[str, Any]], pool: str):
    """Opened only when both segments at the pool's main K are at the bound."""

    means = {
        s: cells[s, MAIN[pool]]["band"]["difference"]["main"]["mean"] for s in SEGMENTS
    }
    holds = all(value is not None and value >= MEANINGFUL for value in means.values())
    return {"means": means, "holds": holds}


# --- one cell ------------------------------------------------------------------------------------


def against_1875(
    traded: Mapping[str, mb.Traded],
    gone: Mapping[str, int],
    dates: Sequence[date],
    first: int,
    expected: Mapping[str, Any],
) -> list[str]:
    """Where the three methods or the paired windows differ from #1875."""

    mine: dict[str, Any] = {}
    for name in mb.TRADED:
        block = mb.method_block(traded[name], gone[name], name != "pool", {})
        block["windows"] = mb.window_trades(traded[name], dates, first)
        mine[name] = {key: block[key] for key in CHECKED}
    theirs = {
        name: {key: expected["methods"][name][key] for key in CHECKED}
        for name in mb.TRADED
    }
    windows = {
        cost: mb.paired(
            traded["list"].returns[cost], traded["momentum"].returns[cost], dates
        )
        for cost in mb.COSTS
    }
    return ec.differing(
        {"methods": mine, "paired": windows,
         "span": [dates[0].isoformat(), dates[-1].isoformat()]},
        {"methods": theirs, "paired": expected["paired"][mb.MAIN_PAIR],
         "span": [expected["first_session"], expected["last_session"]]},
    )  # fmt: skip


def gap_cell(
    market,
    days: Sequence[bb.Day],
    momentum: Sequence[bb.Day],
    universes: Sequence[Universe],
    statuses: Mapping[int, str],
    end: int,
    pool: str,
    hold: int,
    expected: Mapping[str, Any],
    quote: Callable,
    everything: dict,
) -> tuple[dict[str, Any], dict[str, list[float]], list[date], list[list[Any]]]:
    panel = market.panel
    if (
        not [d.day for d in days]
        == [d.day for d in momentum]
        == [u.day for u in universes]
    ):
        raise GapError("the lists and the universes do not have the same dates")
    ended = bb.last_bars(panel, statuses)
    position = {day: k for k, day in enumerate(panel.sessions)}
    by_position = {position[item.day]: item for item in universes}
    span = bb.variant_span([position[item.day] for item in days], end, hold)
    if span is None:
        raise GapError(f"no list date of {pool} is sold in the segment")
    kept, first, last = span
    dates = panel.sessions[first : last + 1]
    floor = mb.floors()[1][pool]
    listed = {
        name: {
            position[item.day]: bb.selected_ids(getattr(item, bb._attr(pool)))
            for item in source
        }
        for name, source in (("list", days), ("momentum", momentum), ("pool", days))
    }
    gone, picks = {}, {}

    def buys(names: Mapping[int, Sequence[int]]) -> dict[int, list[int]]:
        return bb.tradable_picks(
            {s + 1: list(names[s]) for s in kept}, ended, Counter()
        )

    traded = {}
    for name in mb.TRADED:
        top = None if name == "pool" else TOP
        picks[name] = buys(listed[name])
        traded[name] = mb.trade(picks[name], quote, first, last, hold, top)
        gone[name] = sum(
            hg.due_names(listed[name][s], s + 1, ended, top)[1] for s in kept
        )
    problems = against_1875(traded, gone, dates, first, expected)
    if problems:
        raise GapError(f"{pool} K={hold}: not #1875's cell: {problems[:10]}")

    liquid = {s: item.between(floor) for s, item in by_position.items()}
    ranked = {s: rankable(panel, by_position[s].day, n) for s, n in liquid.items()}
    filled, perfect = quote, ideal(quote)

    def returns(names, how, top):
        return costless_returns(names, how, first, last, hold, top)

    whole, able = buys(liquid), buys(ranked)
    series = {
        "universe": returns(whole, perfect, None),
        "universe_filled": returns(whole, filled, None),
        "list_candidates": returns(picks["pool"], perfect, None),
        "list_candidates_filled": traded["pool"].returns["gross"],
        "momentum_candidates": returns(able, perfect, None),
        "momentum_candidates_filled": returns(able, filled, None),
    }
    for side in SIDES:
        series[f"{side}_top"] = returns(picks[side], perfect, TOP)
        series[f"{side}_filled"] = traded[side].returns["gross"]
        series[f"{side}_net"] = traded[side].returns["net"]
    blocks = blocks_of(series)
    bound = MEANINGFUL / hold
    sessions_a_year = Counter(day.year for day in panel.sessions)
    band, rows = band_cell(
        market, [by_position[s] for s in kept], kept, quote, end, ended, pool, hold,
        everything,
    )  # fmt: skip
    cell = {
        "pool": pool,
        "hold": hold,
        "first_session": dates[0].isoformat(),
        "last_session": dates[-1].isoformat(),
        "list_dates": len(kept),
        "bound": bound,
        "blocks": {
            name: intervals(values, hold, bound, resample=name in ("total", *BLOCKS))
            for name, values in blocks.items()
        },
        "fill_first": fill_first(series),
        "paired_1875": expected["paired"][mb.MAIN_PAIR]["net"],
        "years": by_year(series, blocks, dates, sessions_a_year),
        "band": band,
    }
    return cell, series, dates, rows


# --- the definitions -------------------------------------------------------------------------------


def definitions() -> dict[str, Any]:
    own = [
        block_length, circular_sums, block_error, resampled, interval, intervals,
        large, small, conclude, Universe, rankable, ideal, costless_returns, blocks_of,
        fill_first, by_year, day_trades, breakeven_slippage, capacity, side_block,
        band_cell, item_137, against_1875, gap_cell,
    ]  # fmt: skip
    return {
        "version": VERSION,
        "design": DESIGN,
        "proposal": PROPOSAL,
        "decision": DECISION,
        "alpha": ALPHA,
        "power": POWER,
        "meaningful": MEANINGFUL,
        "wide_block": WIDE_BLOCK,
        "resamples": RESAMPLES,
        "seed": SEED,
        "outside": OUTSIDE,
        "inside": INSIDE,
        "participation": PARTICIPATION,
        "notes": list(NOTES),
        "momentum_baseline": mb.definitions_sha256(),
        "code": {
            f.__qualname__: hashlib.sha256(
                inspect.getsource(f).encode("utf-8")
            ).hexdigest()
            for f in (*own, nd.t_quantile)
        },
    }


def definitions_sha256() -> str:
    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- the run ------------------------------------------------------------------------------------------


def verify_1875(folder: Path, names: Sequence[str]) -> dict[str, str]:
    """{file: sha256} of the stored cells and momentum lists read."""

    listed = {}
    for line in (folder / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        if line.strip():
            digest, name = line.split(maxsplit=1)
            listed[name.lstrip("*").removeprefix("./")] = digest
    out = {}
    for name in names:
        actual = hashlib.sha256((folder / name).read_bytes()).hexdigest()
        if listed.get(name) != actual:
            raise GapError(f"{name}: sha256 differs from SHA256SUMS")
        out[name] = actual
    return out


def write_rows(path: Path, header: Sequence[str], rows: Sequence[Sequence[Any]]):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def run(
    db: Path,
    out: Path,
    lists: Path,
    evidence: Path,
    segments: Sequence[str] = SEGMENTS,
    pools: Sequence[str] = tuple(MAIN),
    holds: Sequence[int] = HOLDS,
    first_t: date = bb.FIRST_T,
    progress: Callable[[str], None] = lambda text: None,
) -> dict[tuple[str, str, int], dict[str, Any]]:
    started, timings = time.monotonic(), {}
    for folder in (lists, evidence):
        if out.resolve().is_relative_to(folder.resolve()):
            raise GapError("--out is inside an evidence directory (read only)")
    if out.exists() and any(out.iterdir()):
        raise GapError("--out is not empty; use a new one")
    names = [f"run1/momentum/{segment}.json" for segment in segments] + [
        f"run1/cells/{s}-{p}-K{k}.json" for s in segments for p in pools for k in holds
    ]
    copy = pr.copy_facts(db)
    source = {
        "latest": copy["latest"],
        "alembic": copy["alembic"],
        "first_t": first_t.isoformat(),
        "definitions_sha256": definitions_sha256(),
        "tool_commit": lib._load("explore_research").tool_commit(),
        "lists_1842_sha256": mb.verify_lists(lists),
        "evidence_1875_sha256": verify_1875(evidence, names),
    }
    out.mkdir(parents=True, exist_ok=True)
    tick = time.monotonic()
    market, statuses = ec.load_market(db, out, first_t)
    panel = market.panel
    timings["load_market"] = time.monotonic() - tick
    taiex_days = [day for day in panel.sessions if day in panel.index_close]
    at_of = {day: at for at, day in enumerate(taiex_days)}
    cells = {}
    for segment in segments:
        tick = time.monotonic()
        stored = ec.read_json(lists / mb.LISTS / f"{segment}.json")
        days = mb.days_of(stored["days"], segment)
        made = mb.momentum_lists(panel, days)
        theirs = ec.read_json(evidence / "run1" / "momentum" / f"{segment}.json")
        if made != {"days": theirs["days"], "coverage": theirs["coverage"]}:
            raise GapError(f"{segment}: not #1875's momentum lists")
        momentum = mb.days_of(made["days"], segment)
        universes = [Universe(panel, taiex_days, at_of[item.day]) for item in days]
        end = bb.segment_end(
            panel.sessions, next(s for s in bb.SEGMENTS if s.key == segment)
        )
        quote = remembered(bb.exit_quote(market, bb.last_bars(panel, statuses)))
        timings[f"universes-{segment}"] = time.monotonic() - tick
        progress(f"{segment}: {len(days)} list dates")
        for hold in holds:
            everything: dict[int, float | None] = {}
            for pool in pools:
                tick = time.monotonic()
                name = f"{segment}-{pool}-K{hold}"
                cell, series, dates, rows = gap_cell(
                    market, days, momentum, universes, statuses, end, pool, hold,
                    ec.read_json(evidence / "run1" / "cells" / f"{name}.json"),
                    quote, everything,
                )  # fmt: skip
                cell = {"source": source, "segment": segment, **cell}
                cells[segment, pool, hold] = cell
                ec.write_json(out / "cells" / f"{name}.json", cell)
                write_rows(
                    out / "daily" / f"{name}.csv",
                    ["date", *series],
                    [[d.isoformat(), *v] for d, *v in zip(dates, *series.values())],
                )
                write_rows(
                    out / "band" / f"{name}.csv",
                    ["list_date", "outside", "inside", "all_tradable", "liquid"],
                    rows,
                )
                timings[name] = time.monotonic() - tick
                progress(f"{name}: {timings[name]:.0f}s")
    if len(cells) == len(SEGMENTS) * len(MAIN) * len(HOLDS):
        write_report(out, cells, source)
    peak = lib._load("backtest_research").peak_memory_gb()
    ec.write_json(
        out / "timings.json",
        {
            **{key: round(value, 1) for key, value in timings.items()},
            "elapsed": round(time.monotonic() - started, 1),
            "peak_memory_gb": None if peak is None else round(peak, 2),
        },
    )
    return cells


# --- the report -----------------------------------------------------------------------------------------

BLOCK_NAMES = {
    "total": "總差距",
    "screen": "篩池",
    "rank": "池內排序",
    "fill": "成交",
    "cost": "成本",
}
SIDE_NAMES = {"list": "現行名單", "momentum": "簡單動能"}
RESULTS = {
    "large": "分得出而且夠大",
    "small": "可以排除有意義的差距",
    "unclear": "分不出來",
}


def verdicts(cells: Mapping[tuple[str, str, int], Mapping[str, Any]]):
    out = []
    for pool, hold in MAIN.items():
        mine = {(s, k): c for (s, p, k), c in cells.items() if p == pool}
        explore, used = (mine[s, hold]["blocks"] for s in SEGMENTS)
        bound = MEANINGFUL / hold
        out.append(
            {
                "pool": pool,
                "hold": hold,
                "bound": bound,
                "result": conclude(explore["total"], used["total"], bound),
                "days": explore["total"]["main"]["days"],
                "days_needed": explore["total"]["main"].get("days_needed"),
                "blocks": {
                    block: conclude(explore[block], used[block], bound)
                    for block in BLOCKS
                },
                "item_137": item_137(mine, pool),
            }
        )
    return out


def _daily(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:+.3f}"


def _range(one: Mapping[str, Any], text=_daily, keys=("low", "high")) -> str:
    return "～".join(text(one.get(key)) for key in keys)


def head(cell: Mapping[str, Any]) -> list[Any]:
    return mb.head(cell)


def gap_table(cells: Sequence[Mapping[str, Any]]) -> list[str]:
    rows = []
    for cell in cells:
        for name, label in BLOCK_NAMES.items():
            main, wide = cell["blocks"][name]["main"], cell["blocks"][name]["wide"]
            rows.append(
                [*head(cell), label, main["days"], _daily(main["mean"]), _range(main),
                 _range(wide), _range(main, keys=("resampled_low", "resampled_high")),
                 _daily(main.get("detectable")).lstrip("+"),
                 _daily(cell["bound"]).lstrip("+"), main.get("days_needed", "—")]
            )  # fmt: skip
    return hp.table(
        ["段", "池", "K", "塊", "天數", "每日平均", "95% 區間", "95% 區間（60 日區塊）",
         "重抽百分位（核對）", "最小可偵測差距", "界線", "要多少交易日"],
        rows,
    )  # fmt: skip


def side_table(cells: Sequence[Mapping[str, Any]]) -> list[str]:
    rows = [
        [*head(cell), SIDE_NAMES[side], BLOCK_NAMES[block], _daily(one["mean"]),
         _range(one), _daily(one.get("detectable")).lstrip("+")]
        for cell in cells
        for side in SIDES
        for block in BLOCKS
        for one in [cell["blocks"][f"{side}_{block}"]["main"]]
    ]  # fmt: skip
    return hp.table(
        ["段", "池", "K", "哪一邊", "塊", "每日平均", "95% 區間", "最小可偵測差距"],
        rows,
    )


def order_table(cells: Sequence[Mapping[str, Any]]) -> list[str]:
    rows = []
    for cell in cells:
        mean = {b: cell["blocks"][b]["main"]["mean"] for b in BLOCKS}
        other = cell["fill_first"]
        rows.append(
            [*head(cell), *(_daily(mean[b]) for b in ("screen", "rank", "fill")),
             _daily(other["screen"]), _daily(other["rank"]),
             _daily(other["universe_fill"])]
        )  # fmt: skip
    return hp.table(
        ["段", "池", "K", "篩池", "池內排序", "成交", "篩池（成交先算）",
         "池內排序（成交先算）", "母體的成交（兩邊抵銷）"],
        rows,
    )  # fmt: skip


def year_table(cells: Sequence[Mapping[str, Any]]) -> list[str]:
    rows = [
        [*head(cell), f"{y['year']}{'（不滿一年）' if y['partial'] else ''}",
         y["sessions"], *(ec._points(y[name]) for name in BLOCK_NAMES),
         ec._pct(y["list_return"]), ec._pct(y["momentum_return"])]
        for cell in cells
        for y in cell["years"]
    ]  # fmt: skip
    return hp.table(
        ["段", "池", "K", "年", "天數", *BLOCK_NAMES.values(), "現行名單報酬",
         "簡單動能報酬"],
        rows,
    )  # fmt: skip


def band_table(cells: Sequence[Mapping[str, Any]]) -> list[str]:
    rows = []
    for cell in cells:
        band = cell["band"]
        main, other = band["difference"]["main"], band["all_less_liquid"]["main"]
        rows.append(
            [*head(cell), main["days"], ec._points(main["mean"]),
             _range(main, ec._points), _range(band["difference"]["wide"], ec._points),
             ec._points(main.get("detectable")).lstrip("+"),
             ec._pct(band["sides"]["outside"]["mean"]),
             ec._pct(band["sides"]["inside"]["mean"]), ec._points(other["mean"]),
             _range(other, ec._points)]
        )  # fmt: skip
    return hp.table(
        ["段", "池", "K", "名單日", "門檻外 − 門檻內（每筆）", "95% 區間",
         "95% 區間（60 日區塊）", "最小可偵測差距", "門檻外淨報酬", "門檻內淨報酬",
         "全部可交易 − 流動母體（參考）", "它的 95% 區間"],
        rows,
    )  # fmt: skip


def fills_table(cells: Sequence[Mapping[str, Any]]) -> list[str]:
    rows = []
    for cell in cells:
        for name, label in (("outside", "門檻外"), ("inside", "門檻內")):
            s = cell["band"]["sides"][name]
            slip = s["breakeven_slippage"]
            rows.append(
                [*head(cell), label, s["due"], ec._pct(s["buy_share"], 2),
                 f"{s['limit_up']}／{s['not_tradable']}／{s['gone_before_buy']}",
                 ec._pct(s["sale_share"], 2), f"{s['delayed']}／{s['unsold']}",
                 *("—" if v is None else f"{v / 1e4:,.1f}"
                   for v in s["capacity"].values()),
                 "不適用" if slip is None else f"{slip * 1e4:.1f}"]
            )  # fmt: skip
    return hp.table(
        ["段", "池", "K", "哪一側", "應買", "T＋1 買得到",
         "沒買到：鎖漲停／不能買／已下市", "到期日賣得掉", "延後賣／段末沒賣掉",
         "每檔能進（萬元）：中位數", "第 25 百分位", "第 10 百分位",
         "損益歸零的單邊滑價（bps）"],
        rows,
    )  # fmt: skip


def verdict_table(found: Sequence[Mapping[str, Any]]) -> list[str]:
    rows = [
        [hp.POOLS[v["pool"]], v["hold"], RESULTS[v["result"]], v["days"],
         f"{v['days_needed'] / SESSIONS_A_YEAR:.0f} 年" if v["days_needed"] else "—",
         v["days_needed"], *(RESULTS[v["blocks"][b]] for b in BLOCKS)]
        for v in found
    ]  # fmt: skip
    return hp.table(
        ["池", "主看 K", "結論", "探索段天數", "大約要幾年",
         "要多少交易日",
         *(f"{BLOCK_NAMES[b]}（只描述）" for b in BLOCKS)],
        rows,
    )  # fmt: skip


def item_table(found: Sequence[Mapping[str, Any]]) -> list[str]:
    rows = [
        [hp.POOLS[v["pool"]], v["hold"],
         *(ec._points(v["item_137"]["means"][s]) for s in SEGMENTS),
         "成立" if v["item_137"]["holds"] else "不成立（平均看不出跡象）"]
        for v in found
    ]  # fmt: skip
    return hp.table(["池", "主看 K", "探索段", "已用段", "第 137 項的條件"], rows)


def markdown(
    cells: Sequence[Mapping[str, Any]],
    found: Sequence[Mapping[str, Any]],
    source: Mapping[str, Any],
) -> str:
    sections = [
        ("結論（條件事先寫死）", verdict_table(found)),
        ("第 137 項的條件：兩段每筆都 ≥ +0.34 個百分點", item_table(found)),
        ("現行名單 − 簡單動能，每日報酬（百分點）", gap_table(cells)),
        ("兩邊各自的四塊，每日報酬（百分點）", side_table(cells)),
        ("換順序（每日平均，百分點）", order_table(cells)),
        ("逐年：每日差的合計（百分點），只算描述", year_table(cells)),
        ("鄰近帶：每筆淨報酬（百分點）", band_table(cells)),
        ("鄰近帶：成交、容量與滑價", fills_table(cells)),
    ]
    lines = [
        f"# 動能差距（{TOOL} 第 {VERSION} 版，#{DESIGN}）",
        "",
        f"**{LABEL}。**",
        "",
        f"- 定義：[草案]({PROPOSAL})、[決定]({DECISION})",
        f"- `tool_commit` `{source['tool_commit']}`；`definitions_sha256` "
        f"`{source['definitions_sha256']}`",
        f"- 研究 DB：最新交易日 {source['latest']}，alembic `{source['alembic']}`",
        "- 每一格的現行名單、動能與同池都和 #1875 完全相同。驗證段沒有輸出。",
        *(f"- {note}" for note in NOTES),
        "",
    ]
    for title, table in sections:
        lines += [f"## {title}", "", *table, ""]
    return "\n".join(lines)


def write_report(out: Path, cells, source: Mapping[str, Any]) -> None:
    ordered = [cells[s, p, k] for s in SEGMENTS for p in MAIN for k in HOLDS]
    found = verdicts(cells)
    ec.write_json(out / "verdict.json", {"source": source, "pools": found})
    (out / "summary.md").write_text(markdown(ordered, found, source), encoding="utf-8")


# --- the command line ------------------------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"{TOOL}.py", description=__doc__)
    parser.add_argument("--db", required=True, help="the research DB (read only)")
    parser.add_argument("--out", required=True, help="a new directory")
    parser.add_argument("--lists", required=True, help="evidence/1842 (read only)")
    parser.add_argument("--evidence", required=True, help="evidence/1875 (read only)")
    parser.add_argument("--segment", choices=SEGMENTS, action="append")
    parser.add_argument("--pool", choices=tuple(MAIN), action="append")
    parser.add_argument("--hold", type=int, choices=HOLDS, action="append")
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
    try:
        with mb.reading(db):
            run(
                db, Path(args.out), Path(args.lists), Path(args.evidence),
                args.segment or SEGMENTS, args.pool or tuple(MAIN),
                args.hold or HOLDS, args.first,
                progress=lambda text: print(text, file=sys.stderr, flush=True),
            )  # fmt: skip
    except GapError as error:
        print(json.dumps({"stopped": str(error)}, ensure_ascii=False))
        return 3
    print(json.dumps({"out": args.out}))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
