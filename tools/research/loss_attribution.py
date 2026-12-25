"""Why the rebuilt lists lost, and why the winners were missed (#1874).

只列不判: a description, never a test.  No hypothesis is registered, no t or p
value is computed and the validation segment is never read out.  The
definitions, and what would justify a next study, were fixed before any return
was computed (``PROPOSAL``, ``DECISION``; docs/spec/backtest_data.md「失敗與漏選歸因」).

- The lists are #1842's (``lists/`` of its evidence, sha256 checked), never
  rebuilt; the trades are ``backtest_baseline.baseline``'s and each cell must
  equal #1697's, or nothing else of it is computed.
- **Losses**: each trade's net return is split, from T's close, into TAIEX,
  the equal-weight market over TAIEX (the stocks with an industry on T, the
  industries' own universe), the industry over that, the stock over its
  industry, the entry gap (T's close to D's open) and the costs.  A stock
  without an industry is split no further than that market (``unknown``).
  ``residual`` is 0 unless the sale was delayed: then it is the last close to
  the open it was sold at.  A name's first buy only
  (``perf_panel.duplicate_flags``).
- **Misses**: ``perf_panel.coverage_and_misses`` itself, on the ten best of
  each window; the ten worst and every ranked name go through the same
  ``perf_panel.miss_reason`` as controls.  What rose afterwards only explains,
  it never selects.
- The industry of T is ``mainstream_research.group_members``: the latest
  monthly snapshot on or before T (docs/ops/RESEARCH_DB.md), #779's table and,
  after 2024-09, ``industry_members_later``'s.

One file per segment × pool × K under ``cells/``; a file already there is kept
(``--force`` redoes the cells asked for).  The outputs carry no clock
(``timings.json`` apart), so a rerun is byte-identical.  Read only, every
connection by ``read_db.connect`` (through ``evidence_lib.connect_read_only``),
and refused as ``backtest_baseline``.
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
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backtest_baseline as bb  # noqa: E402
import entry_compare as ec  # noqa: E402
import evidence_lib as lib  # noqa: E402
import hold_grid as hg  # noqa: E402
import hold_paired as hp  # noqa: E402
import industry_members_later as iml  # noqa: E402
import mainstream_research as ms  # noqa: E402
import perf_panel as pp  # noqa: E402
import portfolio_research as pr  # noqa: E402
import same_pool_compare as sp  # noqa: E402

VERSION = 1
DESIGN = "1874"
TOOL = "loss_attribution"
_ISSUE = "https://github.com/YiCheng0608/stock-lab/issues/1874#issuecomment-"
PROPOSAL = _ISSUE + "8038157284"
DECISION = _ISSUE + "8038192768"
LABEL = "只列不判，探索段與已用段都看過，不能當成樣本外證據"
SEGMENTS = ec.SEGMENTS
POOLS = ("short_pool", "candidate_pool")
HOLDS = (5, 10, 20)
MAIN = {"short_pool": 5, "candidate_pool": 20}
KINDS = {"short_pool": "short", "candidate_pool": "hold"}  # perf_panel's names
GROUP = "quant"  # perf_panel's historical_sim column
TOP = bb.TOP
MIN_PEERS = pp.MIN_GROUP_MEMBERS  # other members with a return, the stock left out
MIN_SAMPLES = hp.MIN_WINDOWS
TOLERANCE = 1e-9
# industry_members_later's table (docs/ops/RESEARCH_DB.md); with None, T after
# 2024-09 would take #779's last snapshot and --members-later be refused.
MEMBERS_LATER_SHA256: str | None = (
    "c26a72ec4955587df657f56f57321810a9784750d80e9b7ec9ddee1e3a4aa1a2"
)

CAUSES = {
    "market": "大盤",
    "weighting": "權重差",
    "industry": "產業",
    "stock": "個股",
    "gap": "進場跳空",
    "cost": "成本",
}
UNKNOWN, RESIDUAL = "unknown", "residual"
BLOCKS = (*CAUSES, UNKNOWN, RESIDUAL)
BLOCK_NAMES = {**CAUSES, UNKNOWN: "產業未知", RESIDUAL: "殘差"}
BOUGHT, UNRANKED = "bought", "unranked"
OUTCOMES = (BOUGHT, *pp.MISS_REASONS, UNRANKED)

# What would justify a next study, fixed before any return was read.
LOSS_RULE = {
    "mean_at_most": -0.0034,  # about half the round trip, both segments, main K
    "share_of_loss": 0.20,
    "window_share": 0.60,  # of explore's 60-session windows, main K
    "unknown_at_most": 0.20,  # of the trades; the split causes only
}
MISS_RULE = {"share": 0.20, "over_worst": 0.05, "window_share": 0.60}
RULE_WINDOW = "60"
SPLIT_CAUSES = ("industry", "stock")
NEXT_LOSS = {
    "market": "不開（指數條件已結束，#1821）",
    "weighting": "不開（只是基準的加權方式）",
    "industry": "不另開，交給官方產業輪動那一項",
    "stock": "看同池其餘",  # STOCK_NEXT
    "gap": "可開，但不能再是限價等待（#1842）",
    "cost": "不另開，數字交給換手成本與續抱那一項",
}
# Is the stock block of the top 5 worse than the rest of the pool's: in both
# segments, in neither, or in one only.
STOCK_NEXT = {
    "both": "可開排序的研究單",
    "neither": "可開池來源的研究單",
    "mixed": "不開（和同池其餘比，兩段方向不一致）",
}
NEXT_MISS = {"cut_by_rank": "可開排序的研究單", "not_in_pool": "可開池來源的研究單"}


class AttributionError(Exception):
    """The inputs or the split do not hold what the definitions promise."""


# --- one trade -------------------------------------------------------------------------


@dataclass(frozen=True)
class Trade:
    """One closed buy: its list date, its sale and where its return came from."""

    signal: int  # T's session index
    sold: int
    instrument_id: int
    how: str
    net: float
    blocks: dict[str, float]
    no_signal_close: bool = False  # nothing to start from: all of it unknown


def split_trade(
    net: float,
    signal_close: float | None,
    bought_at: float,
    sold_at: float,
    mark: float,
    market: float,
    equal: float | None,
    industry: float | None,
) -> dict[str, float]:
    """The blocks of one net return.  ``market``, ``equal`` and ``industry``
    are returns from T's close to the session of ``mark``, the stock's last
    close held (the sale itself unless it was delayed)."""

    blocks = dict.fromkeys(BLOCKS, 0.0)
    gross = sold_at / bought_at - 1.0
    blocks["cost"] = net - gross
    if signal_close is None:
        blocks[UNKNOWN] = gross
        return blocks
    from_signal = sold_at / signal_close - 1.0
    held = mark / signal_close - 1.0
    blocks["gap"] = gross - from_signal
    blocks["market"] = market
    reached = market if equal is None else equal
    blocks["weighting"] = reached - market
    if industry is None or equal is None:
        blocks[UNKNOWN] = held - reached
    else:
        blocks["industry"] = industry - equal
        blocks["stock"] = held - industry
    blocks[RESIDUAL] = net - math.fsum(blocks.values())
    return blocks


def close_on(
    market, ended: Mapping[int, tuple[int, float]], instrument_id: int, s: int
) -> float | None:
    """``backtest_baseline.exit_quote``'s close when tradable, without working
    out the price limits (every stock of the market is read on every T)."""

    item = market.panel.series.get(instrument_id)
    if item is None:
        return None
    at = item.position.get(market.panel.sessions[s])
    if at is None:
        gone = ended.get(instrument_id)
        return gone[1] if gone is not None and s > gone[0] else None
    if item.is_suspended(at) or not (item.open[at] > 0 and item.close[at] > 0):
        return None
    return float(item.close[at])


def industries_on(members: ms.Context, day: date) -> dict[int, str]:
    """{instrument: official industry} from the latest snapshot to ``day``."""

    groups, _retro, _remapped = ms.group_members(members, day)
    out: dict[int, str] = {}
    for group, ids in sorted(groups.items()):
        for instrument_id in ids:
            out.setdefault(instrument_id, group)
    return out


class Span:
    """The return from T's close to one later close of every stock with an
    industry on T, their equal-weight mean and each industry's."""

    def __init__(self, market, ended, industry: Mapping[int, str], t: int, end: int):
        self.industry = industry
        self.returns: dict[int, float] = {}
        self.sums: dict[str, float] = defaultdict(float)
        self.counts: Counter = Counter()
        for instrument_id in market.panel.listed.get(market.panel.sessions[t], ()):
            group = industry.get(instrument_id)
            if group is None:
                continue
            first = close_on(market, ended, instrument_id, t)
            last = close_on(market, ended, instrument_id, end)
            if first is None or last is None:
                continue
            value = last / first - 1.0
            self.returns[instrument_id] = value
            self.sums[group] += value
            self.counts[group] += 1
        self.equal = statistics.fmean(self.returns.values()) if self.returns else None

    def peers(self, instrument_id: int) -> float | None:
        """The equal-weight return of the stock's industry without the stock;
        None without an industry or with fewer than ``MIN_PEERS`` others."""

        group = self.industry.get(instrument_id)
        if group is None:
            return None
        own = self.returns.get(instrument_id)
        total, count = self.sums[group], self.counts[group]
        if own is not None:
            total, count = total - own, count - 1
        return total / count if count >= MIN_PEERS else None


def split_positions(
    market, ended, quote, members: ms.Context, positions: Sequence[Any]
) -> list[Trade | None]:
    """Each position's ``Trade`` in the given order; None while unsold."""

    panel = market.panel
    index = [panel.index_close.get(day) for day in panel.sessions]
    by_signal: dict[int, list[int]] = defaultdict(list)
    for k, p in enumerate(positions):
        by_signal[p.bought - 1].append(k)
    out: list[Trade | None] = [None] * len(positions)
    for t, rows in sorted(by_signal.items()):
        industry = industries_on(members, panel.sessions[t])
        spans: dict[int, Span] = {}
        for k in rows:
            p = positions[k]
            net = bb.trade_return(p)
            if net is None or p.sold is None:
                continue
            delayed = p.how == "delayed"
            end = p.sold - 1 if delayed else p.sold
            if not (index[t] and index[end]):
                raise AttributionError(f"no TAIEX close on session {t} or {end}")
            if end not in spans:
                spans[end] = Span(market, ended, industry, t, end)
            sale = quote(p.instrument_id, p.sold)
            signal_close = close_on(market, ended, p.instrument_id, t)
            blocks = split_trade(
                net,
                signal_close,
                quote(p.instrument_id, p.bought).open,
                sale.open if delayed else sale.close,
                p.mark,
                index[end] / index[t] - 1.0,
                spans[end].equal,
                spans[end].peers(p.instrument_id),
            )
            if not delayed and abs(blocks[RESIDUAL]) > TOLERANCE:
                raise AttributionError(
                    f"residual {blocks[RESIDUAL]} of {p.instrument_id} on {t}"
                )
            out[k] = Trade(
                t, p.sold, p.instrument_id, p.how, net, blocks, signal_close is None
            )
    return out


# --- many trades -------------------------------------------------------------------------


def _mean(values: Sequence[float]) -> float | None:
    return math.fsum(values) / len(values) if values else None


def means(trades: Sequence[Trade]) -> dict[str, float | None]:
    out = {name: _mean([t.blocks[name] for t in trades]) for name in BLOCKS}
    net = _mean([t.net for t in trades])
    if net is not None and not math.isclose(
        net, math.fsum(out.values()), abs_tol=TOLERANCE
    ):
        raise AttributionError(f"the blocks do not add up to the net return: {net}")
    return out


def worst_cause(trade: Trade) -> str:
    """The most negative block; the first of ``BLOCKS`` on a tie."""

    return min(BLOCKS, key=lambda name: trade.blocks[name])


def summarize_trades(trades: Sequence[Trade]) -> dict[str, Any]:
    """Every trade, and the losing ones (net < 0) apart."""

    losing = [t for t in trades if t.net < 0]
    lost = _mean([t.net for t in losing])
    split = means(losing)
    worst = Counter(worst_cause(t) for t in losing)
    return {
        "trades": len(trades),
        "net": _mean([t.net for t in trades]),
        "means": means(trades),
        "unknown_trades": sum(t.blocks[UNKNOWN] != 0 for t in trades),
        "no_signal_close": sum(t.no_signal_close for t in trades),
        "delayed": sum(t.how == "delayed" for t in trades),
        "losses": len(losing),
        "loss_rate": len(losing) / len(trades) if trades else None,
        "loss_net": lost,
        "loss_means": split,
        "loss_shares": {
            name: None if lost is None else value / lost
            for name, value in split.items()
        },
        "worst": {name: worst.get(name, 0) for name in BLOCKS},
    }


# --- the misses ------------------------------------------------------------------------------


def tally(
    names: Sequence[int], held: set[int], reason: Callable[[int], str], size: int
) -> Counter:
    """``names`` by outcome; short of ``size`` names, the rest is unranked."""

    out = Counter(BOUGHT if i in held else reason(i) for i in names)
    if len(names) < size:
        out[UNRANKED] += size - len(names)
    return out


def miss_day(
    market,
    item: sp.ListDay,
    t: int,
    hold: int,
    end: int,
    held: set[int],
    kind: str,
    rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """One list date: ``perf_panel``'s misses of the ten best (its rows go to
    ``rows``), and the ten worst and every ranked name by the same reasons."""

    cache: dict[tuple, Any] = {}
    before = len(rows)
    pp.coverage_and_misses(
        market, [item], GROUP, hold, end, {item.day: held}, (), kind, cache, rows
    )
    returns = cache[("returns", item.day, hold)]
    liquid = cache[(item.day, kind)]
    names = item.names[GROUP]

    def reason(instrument_id: int) -> str:
        # The buy's quote decides only for a listed name.
        bar = market.quote(instrument_id, t + 1) if instrument_id in names else None
        return pp.miss_reason(instrument_id, names, item.pool, liquid, bar)

    best = sorted(returns, key=lambda i: (-returns[i], i))[: pp.MISS_TOP]
    worst = sorted(returns, key=lambda i: (returns[i], i))[: pp.MISS_TOP]
    out = {
        "signal": t,
        "best": tally(best, held, reason, pp.MISS_TOP),
        "worst": tally(worst, held, reason, pp.MISS_TOP),
        "every": tally(list(returns), held, reason, 0),
        "no_return": len(market.panel.listed.get(market.panel.sessions[t + 1], ()))
        - len(returns),
    }
    theirs = Counter(row["reason"] for row in rows[before:])
    if theirs != Counter(
        {k: v for k, v in out["best"].items() if k in pp.MISS_REASONS}
    ):
        raise AttributionError(f"{item.day}: not perf_panel's misses")
    if out["every"]["not_tradable"]:
        raise AttributionError(f"{item.day}: a tradable listed name was not bought")
    return out


def summarize_misses(days: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The outcomes over list dates: counts, their denominator and shares."""

    out: dict[str, Any] = {
        "list_dates": len(days),
        "no_return": sum(day["no_return"] for day in days),
    }
    for side in ("best", "worst", "every"):
        counts: Counter = Counter()
        for day in days:
            counts.update(day[side])
        total = sum(counts.values())
        out[side] = {
            "total": total,
            "counts": {name: counts.get(name, 0) for name in OUTCOMES},
            "shares": {
                name: counts.get(name, 0) / total if total else None
                for name in OUTCOMES
            },
        }
    out["best_less_worst"] = {
        name: None
        if not days
        else out["best"]["shares"][name] - out["worst"]["shares"][name]
        for name in OUTCOMES
    }
    return out


# --- the windows ------------------------------------------------------------------------------


def windows_of(
    dates: Sequence[date],
    first: int,
    hold: int,
    trades: Sequence[Trade],
    misses: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """The non-overlapping 60 and 120 session windows (#1832's main start).  A
    trade, or a list date, counts only when bought and sold inside; one bought
    inside and sold after is counted as crossing and left out."""

    out: dict[str, Any] = {}
    for width, stride in hp.STRIDES.items():
        ends = bb.window_ends(len(dates), width)
        spans = [(dates[e + 1 - width].isoformat(), dates[e].isoformat()) for e in ends]
        picked = hp.pick_windows(spans, stride, 0)
        rows = []
        for k in picked:
            low, high = first + ends[k] + 1 - width, first + ends[k]
            begun = [t for t in trades if low <= t.signal + 1 <= high]
            inside = [t for t in begun if t.sold <= high]
            listed = [m for m in misses if low <= m["signal"] + 1 <= high]
            whole = [m for m in listed if m["signal"] + hold <= high]
            split = summarize_trades(inside)
            missed = summarize_misses(whole)
            rows.append(
                {
                    "start": spans[k][0],
                    "end": spans[k][1],
                    "independent": width // hold,
                    "crossing_trades": len(begun) - len(inside),
                    "crossing_list_dates": len(listed) - len(whole),
                    **{
                        name: split[name]
                        for name in (
                            "trades", "net", "means",
                            "losses", "loss_net", "loss_shares",
                        )
                    },
                    "list_dates": missed["list_dates"],
                    "best_shares": missed["best"]["shares"],
                    "best_less_worst": missed["best_less_worst"],
                }
            )  # fmt: skip
        out[str(width)] = {
            "windows": len(rows),
            "thin": len(rows) < MIN_SAMPLES,
            "negative": {
                name: sum((r["means"][name] or 0.0) < 0 for r in rows)
                for name in BLOCKS
            },
            "positive_difference": {
                name: sum((r["best_less_worst"][name] or 0.0) > 0 for r in rows)
                for name in OUTCOMES
            },
            "rows": rows,
        }
    return out


# --- one cell -----------------------------------------------------------------------------------


def attribute_cell(
    market,
    members: ms.Context,
    days: Sequence[bb.Day],
    statuses: Mapping[int, str],
    end: int,
    regimes_at: Mapping[date, str],
    pool: str,
    hold: int,
    expected: Mapping[str, Any] | None,
    progress: Callable[[str], None] = lambda text: None,
) -> tuple[dict[str, Any], list[Trade | None], list[bool], list[dict[str, Any]]]:
    """One segment × pool × K: the cell, its top-5 trades with their duplicate
    flags, and ``perf_panel``'s miss rows.  When the baseline differs from
    #1697's cell (``expected``) nothing else is computed."""

    panel = market.panel
    ended = bb.last_bars(panel, statuses)
    part = bb.baseline(
        market, days, statuses, end, regimes_at, progress, holds={pool: (hold,)}
    )
    grid = ec.grid_cell(part, days, pool, hold, panel, ended, end)
    problems = [] if expected is None else ec.differing(grid, expected)
    samples = grid["top5"]["samples"]
    cell: dict[str, Any] = {
        "pool": pool,
        "hold": hold,
        "main": hold == MAIN[pool],
        "baseline_check": "not_checked"
        if expected is None
        else ("different" if problems else "same"),
        "baseline_differences": problems[:50],
        "samples": samples,
        "thin": samples["independent"] < MIN_SAMPLES,
        "fills": grid["top5"]["fills"],
        "expectancy": grid["top5"]["all"].get("expectancy"),
        "max_drawdown": grid["top5"]["all"]["max_drawdown"],
    }
    if problems:
        return cell, [], [], []
    position = {day: k for k, day in enumerate(panel.sessions)}
    names, first, _last = ec.due_plan(days, pool, hold, end, position, ended)
    quote = bb.exit_quote(market, ended)

    positions = part["variants"][f"{pool}:K{hold}:top5"]["_positions"]
    flags = hg.first_flags(positions)
    trades = split_positions(market, ended, quote, members, positions)
    kept = [t for t, dup in zip(trades, flags) if t is not None and not dup]
    cell["top5"] = summarize_trades(kept)
    cell["duplicates_left_out"] = sum(flags)
    cell["unsold"] = sum(t is None for t in trades)
    ours = cell["top5"]
    if ours["trades"] != grid["top5"]["all"]["trades"] or (
        ours["trades"]
        and not math.isclose(ours["net"], cell["expectancy"], abs_tol=TOLERANCE)
    ):
        raise AttributionError("the split trades are not the baseline's")

    rest = [
        p
        for p in part["variants"][f"{pool}:K{hold}:pool"]["_positions"]
        if p.instrument_id not in names[p.bought - 1]
    ]
    others = split_positions(market, ended, quote, members, rest)
    cell["rest_of_pool"] = summarize_trades(
        [t for t, dup in zip(others, hg.first_flags(rest)) if t is not None and not dup]
    )
    progress(f"{pool} K={hold}: trades split")

    held: dict[int, set[int]] = defaultdict(set)
    for p in positions:
        held[p.bought - 1].add(p.instrument_id)
    pools = {position[d.day]: bb.selected_ids(getattr(d, bb._attr(pool))) for d in days}
    miss_rows: list[dict[str, Any]] = []
    missed = [
        miss_day(
            market,
            sp.ListDay(panel.sessions[t], pools[t], {GROUP: list(names[t])}, {}),
            t, hold, end, held[t], KINDS[pool], miss_rows,
        )
        for t in sorted(names)
    ]  # fmt: skip
    cell["misses"] = summarize_misses(missed)
    dates = part["variants"][f"{pool}:K{hold}:top5"]["_dates"]
    cell["windows"] = windows_of(dates, first, hold, kept, missed)
    progress(f"{pool} K={hold}: misses done")
    return cell, trades, flags, miss_rows


# --- what would justify a next study ----------------------------------------------------------------


def _all(checks: Mapping[str, bool]) -> dict[str, Any]:
    return {"checks": dict(checks), "met": all(checks.values())}


def judge(cells: Mapping[tuple[str, str, int], Mapping[str, Any]]) -> dict[str, Any]:
    """``LOSS_RULE`` and ``MISS_RULE`` on the twelve cells; every condition is
    listed, a value that is missing never meets one.  ``open``: at most one
    study of each side, the worst mean or the widest difference of those met."""

    def below(value: float | None, limit: float) -> bool:
        return value is not None and value <= limit

    def at_least(value: float | None, limit: float) -> bool:
        return value is not None and value >= limit

    out: dict[str, Any] = {}
    candidates: dict[str, list[tuple[float, str, str, str]]] = {
        "losses": [], "misses": [],
    }  # fmt: skip
    for pool in POOLS:
        main = [cells[s, pool, MAIN[pool]] for s in SEGMENTS]
        other = [cells[s, pool, k] for s in SEGMENTS for k in HOLDS if k != MAIN[pool]]
        windows = cells["explore", pool, MAIN[pool]]["windows"][RULE_WINDOW]
        count = windows["windows"]
        losses, misses = {}, {}
        for cause in CAUSES:
            checks = {
                "mean": all(
                    below(c["top5"]["means"][cause], LOSS_RULE["mean_at_most"])
                    for c in main
                ),
                "share_of_loss": all(
                    at_least(
                        c["top5"]["loss_shares"][cause], LOSS_RULE["share_of_loss"]
                    )
                    for c in main
                ),
                "other_holds": all(
                    (c["top5"]["means"][cause] or 0.0) < 0 for c in other
                ),
                "windows": count > 0
                and windows["negative"][cause] / count >= LOSS_RULE["window_share"],
            }
            if cause in SPLIT_CAUSES:
                checks["known_industry"] = all(
                    c["top5"]["trades"] > 0
                    and c["top5"]["unknown_trades"] / c["top5"]["trades"]
                    <= LOSS_RULE["unknown_at_most"]
                    for c in main
                )
            following = NEXT_LOSS[cause]
            if cause == "stock":
                worse = [
                    (c["top5"]["means"][cause] or 0.0)
                    < (c["rest_of_pool"]["means"][cause] or 0.0)
                    for c in main
                ]
                side = "both" if all(worse) else "mixed" if any(worse) else "neither"
                following = STOCK_NEXT[side]
            losses[cause] = {**_all(checks), "next": following}
            if losses[cause]["met"] and following.startswith("可開"):
                size = sum(c["top5"]["means"][cause] for c in main) / len(main)
                candidates["losses"].append((size, pool, cause, following))
        for reason, following in NEXT_MISS.items():
            checks = {
                "share": all(
                    at_least(c["misses"]["best"]["shares"][reason], MISS_RULE["share"])
                    for c in main
                ),
                "over_worst": all(
                    at_least(
                        c["misses"]["best_less_worst"][reason], MISS_RULE["over_worst"]
                    )
                    for c in main
                ),
                "other_holds": all(
                    (c["misses"]["best_less_worst"][reason] or 0.0) > 0 for c in other
                ),
                "windows": count > 0
                and windows["positive_difference"][reason] / count
                >= MISS_RULE["window_share"],
            }
            misses[reason] = {**_all(checks), "next": following}
            if misses[reason]["met"]:
                size = sum(c["misses"]["best_less_worst"][reason] for c in main)
                candidates["misses"].append(
                    (-size / len(main), pool, reason, following)
                )
        out[pool] = {"losses": losses, "misses": misses}
    out["open"] = {
        side: None
        if not found
        else dict(zip(("pool", "cause", "next"), min(found)[1:], strict=True))
        for side, found in candidates.items()
    }
    return out


# --- the definitions ------------------------------------------------------------------------------------


def definitions() -> dict[str, Any]:
    """Everything the attribution is defined by (``definitions_sha256``)."""

    own = [
        split_trade, close_on, industries_on, Span, split_positions, means,
        worst_cause, summarize_trades, tally, miss_day, summarize_misses,
        windows_of, attribute_cell, judge, read_snapshots,
    ]  # fmt: skip
    imported = [
        pp.coverage_and_misses, pp.miss_reason, pp.window_returns, pp.liquid_universe,
        ec.due_plan, ec.grid_cell, hp.pick_windows, ms.group_members, ms.group_of,
        ms.snapshot_on, ms.instrument_on, ms.read_members,
    ]  # fmt: skip
    return {
        "version": VERSION,
        "design": DESIGN,
        "proposal": PROPOSAL,
        "decision": DECISION,
        "label": LABEL,
        "segments": list(SEGMENTS),
        "pools": list(POOLS),
        "holds": list(HOLDS),
        "main": MAIN,
        "kinds": KINDS,
        "group": GROUP,
        "top": TOP,
        "blocks": list(BLOCKS),
        "outcomes": list(OUTCOMES),
        "min_peers": MIN_PEERS,
        "miss_top": pp.MISS_TOP,
        "min_samples": MIN_SAMPLES,
        "strides": {str(k): v for k, v in hp.STRIDES.items()},
        "loss_rule": LOSS_RULE,
        "miss_rule": MISS_RULE,
        "rule_window": RULE_WINDOW,
        "split_causes": list(SPLIT_CAUSES),
        "next": {**NEXT_LOSS, **NEXT_MISS, "stock": STOCK_NEXT},
        "members": [
            ms.MEMBERS_SHA256,
            MEMBERS_LATER_SHA256,
            ms.RETROACTIVE,
            list(ms.SOURCE_EXCHANGES),
        ],
        "remap_2023": ms.REMAP_2023,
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


# --- the inputs ------------------------------------------------------------------------------------------


def verify_lists(evidence: Path) -> dict[str, str]:
    """{file: sha256} of #1842's lists, after every file of its ``SHA256SUMS``
    was checked."""

    out = {}
    for line in (evidence / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        digest, name = line.split(maxsplit=1)
        name = name.lstrip("*").removeprefix("./")
        if hashlib.sha256((evidence / name).read_bytes()).hexdigest() != digest:
            raise AttributionError(f"{name}: sha256 differs from SHA256SUMS")
        out[name] = digest
    wanted = [f"run1/lists/{segment}.json" for segment in SEGMENTS]
    missing = [name for name in wanted if name not in out]
    if missing:
        raise AttributionError(f"SHA256SUMS does not list {missing}")
    return {name: out[name] for name in wanted}


def load_days(evidence: Path, segment: str) -> tuple[list[bb.Day], dict[str, Any]]:
    """One segment's list dates and what #1842 made them from."""

    folder = evidence / "run1"
    made_from = ec.read_json(folder / "lists" / f"{segment}.json")["source"]
    days = ec.load_lists(folder, segment, made_from)
    outside = [d.day for d in days if bb.segment_of(d.day).key != segment]
    if outside:
        raise AttributionError(f"{segment}: list dates of another segment {outside}")
    return days, made_from


def later_problems(path: Path | None) -> list[str]:
    """Refusals of ``--members-later``: it must be the pinned table, and given
    once one is pinned."""

    if path is None and MEMBERS_LATER_SHA256 is None:
        return []
    if path is None or not path.is_file():
        return [f"{path or iml.TABLE_NAME} does not exist (the months after 2024-09)"]
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != MEMBERS_LATER_SHA256:
        return [f"{path} has sha256 {digest}, not {MEMBERS_LATER_SHA256}"]
    return []


def read_snapshots(path: Path, later: Path | None, end: date):
    """#779's snapshots, then the later ones; the two never overlap."""

    snapshots = ms.read_members(path, end)
    if later is not None:
        more = ms.read_members(later, end)
        if more and min(more) <= max(snapshots, default=date.min):
            raise AttributionError(f"{later}: a month #779's table has already")
        snapshots = {**snapshots, **more}
    return snapshots


# --- the run ----------------------------------------------------------------------------------------------

TRADE_FIELDS = (
    "list_date", "buy_date", "sell_date", "exchange", "symbol", "how",
    "duplicate_hold", "net", *BLOCKS,
)  # fmt: skip


def write_trades(
    path: Path, panel, trades: Sequence[Trade | None], flags: Sequence[bool]
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(TRADE_FIELDS)
        for trade, dup in zip(trades, flags, strict=True):
            if trade is None:
                continue
            exchange, symbol, _name = panel.symbols.get(
                trade.instrument_id, ("", "", "")
            )
            writer.writerow(
                [
                    panel.sessions[trade.signal].isoformat(),
                    panel.sessions[trade.signal + 1].isoformat(),
                    panel.sessions[trade.sold].isoformat(),
                    exchange, symbol, trade.how, dup, round(trade.net, 8),
                    *(round(trade.blocks[name], 8) for name in BLOCKS),
                ]
            )  # fmt: skip


def write_misses(path: Path, rows: Sequence[Mapping[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = (
        "list_date", "window_rank", "exchange", "symbol", "window_return", "reason",
    )  # fmt: skip
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def run(
    db: Path,
    out: Path,
    lists: Path,
    grid: Path | None,
    members_path: Path,
    later: Path | None = None,
    segments: Sequence[str] = SEGMENTS,
    pools: Sequence[str] = POOLS,
    holds: Sequence[int] = HOLDS,
    force: bool = False,
    progress: Callable[[str], None] = lambda text: None,
) -> list[str]:
    """The missing cells, then the report once all twelve exist.  A cell whose
    baseline is not #1697's stops the run; every stored one that differs comes
    back, those of an earlier run too (the caller exits 3 on them)."""

    started, timings = time.monotonic(), {}
    out.mkdir(parents=True, exist_ok=True)
    list_sums = verify_lists(lists)
    days_of = {segment: load_days(lists, segment) for segment in SEGMENTS}
    grids, grid_sums = None, None
    if grid is not None:
        grid_sums = hp.verify_inputs(grid)
        grids = ec.read_json(grid / "run" / "tables.json")["segments"]
    copy = pr.copy_facts(db)
    made_from = days_of[SEGMENTS[0]][1]
    if {made["latest"] for _days, made in days_of.values()} != {copy["latest"]}:
        raise AttributionError(
            f"the lists were made to {made_from['latest']}, the DB is at "
            f"{copy['latest']}"
        )
    source = {
        "latest": copy["latest"],
        "alembic": copy["alembic"],
        "first_t": made_from["first_t"],
        "definitions_sha256": definitions_sha256(),
        "tool_commit": lib._load("explore_research").tool_commit(),
        "evidence_1842_sha256": list_sums,
        "evidence_1697_sha256": grid_sums,
        "members_sha256": [
            hashlib.sha256(path.read_bytes()).hexdigest()
            for path in (members_path, later)
            if path is not None
        ],
    }
    market = statuses = members = regimes_at = None
    stopped = False
    for segment in segments:
        days = days_of[segment][0]
        for pool in pools:
            for hold in holds:
                name = f"{segment}-{pool}-{hold}"
                path = out / "cells" / f"{name}.json"
                if stopped:
                    continue
                if path.exists() and not force:
                    ec._same_source(path, ec.read_json(path), source)
                    progress(f"{path.name}: kept")
                    continue
                if not days:
                    continue
                if market is None:
                    tick = time.monotonic()
                    market, statuses = ec.load_market(
                        db, out, date.fromisoformat(made_from["first_t"])
                    )
                    members = ms.build_context(
                        market,
                        read_snapshots(members_path, later, market.panel.sessions[-1]),
                    )
                    regimes_at = bb.regimes_by_day(market.panel)
                    timings["load_market"] = time.monotonic() - tick
                tick = time.monotonic()
                end = bb.segment_end(
                    market.panel.sessions,
                    next(s for s in bb.SEGMENTS if s.key == segment),
                )
                expected = (
                    None if grids is None else grids[segment]["pools"][pool][str(hold)]
                )
                cell, trades, flags, missed = attribute_cell(
                    market, members, days, statuses, end, regimes_at, pool, hold,
                    expected, progress,
                )  # fmt: skip
                if cell["baseline_check"] != "different":
                    write_trades(
                        out / "trades" / f"{name}.csv", market.panel, trades, flags
                    )
                    write_misses(out / "misses" / f"{name}.csv", missed)
                # Last: the cell's file says the step is finished.
                ec.write_json(path, {"source": source, "segment": segment, **cell})
                timings[name] = time.monotonic() - tick
                stopped = cell["baseline_check"] == "different"
    different = [
        path.stem
        for path in sorted((out / "cells").glob("*.json"))
        if ec.read_json(path)["baseline_check"] == "different"
    ]
    report(out, source)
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


# --- the report ------------------------------------------------------------------------------------------------


def report(out: Path, source: Mapping[str, Any]) -> bool:
    """``summary.md``, ``verdicts.json``, ``losses.csv``, ``misses.csv`` and
    ``windows.csv``, only when the twelve cells are there and all are whole."""

    cells = {}
    for segment in SEGMENTS:
        for pool in POOLS:
            for hold in HOLDS:
                path = out / "cells" / f"{segment}-{pool}-{hold}.json"
                if not path.exists():
                    return False
                cell = ec.read_json(path)
                ec._same_source(path, cell, source)
                if "misses" not in cell:
                    return False
                cells[segment, pool, hold] = cell
    verdicts = judge(cells)
    ec.write_json(out / "verdicts.json", verdicts)
    (out / "summary.md").write_text(markdown(cells, verdicts, source), encoding="utf-8")
    write_tables(out, cells)
    return True


def _pct(value: float | None, digits: int = 1) -> str:
    return "—" if value is None else f"{value * 100:.{digits}f}%"


def _points(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:+.2f}"


def _title(key: tuple[str, str, int]) -> list[str]:
    segment, pool, hold = key
    main = "（主看）" if hold == MAIN[pool] else ""
    return [hp.SEGMENTS[segment], hp.POOLS[pool], f"{hold}{main}"]


GROUPS = {"top5": "前 5 名", "rest_of_pool": "同池其餘"}
HEAD = ["段", "池", "K"]


def loss_tables(cells) -> list[str]:
    names = [BLOCK_NAMES[b] for b in BLOCKS]
    every, losing, shares = [], [], []
    for key, cell in cells.items():
        for group, title in GROUPS.items():
            g = cell[group]
            where = [*_title(key), title]
            every.append(
                [*where, g["trades"], _points(g["net"]),
                 *(_points(g["means"][b]) for b in BLOCKS), g["unknown_trades"]]
            )  # fmt: skip
            losing.append(
                [*where, g["losses"], _pct(g["loss_rate"]), _points(g["loss_net"]),
                 *(_points(g["loss_means"][b]) for b in BLOCKS)]
            )  # fmt: skip
            shares.append(
                [*where, *(_pct(g["loss_shares"][b]) for b in BLOCKS),
                 "／".join(str(g["worst"][b]) for b in BLOCKS)]
            )  # fmt: skip
    return [
        "### 全部筆數的平均（百分點；各塊相加等於淨報酬）", "",
        *hp.table([*HEAD, "組", "筆數", "淨報酬", *names, "產業未知筆數"], every), "",
        "### 賠錢那些筆的平均（百分點）", "",
        *hp.table([*HEAD, "組", "賠錢筆數", "占比", "淨損", *names], losing), "",
        "### 賠錢那些筆：各塊占淨損的比例", "",
        "只挑賠錢的來看，波動最大的個股一定占最多，所以要和同池其餘對照。", "",
        *hp.table([*HEAD, "組", *names, f"最負的一塊筆數（{'／'.join(names)}）"], shares),
        "",
    ]  # fmt: skip


def miss_table(cells) -> list[str]:
    titles = {BOUGHT: "已買到", **pp.MISS_REASONS, UNRANKED: "未知（排不滿 10 名）"}
    rows = []
    for key, cell in cells.items():
        m = cell["misses"]
        for name in OUTCOMES:
            rows.append(
                [*_title(key), f"{titles[name]}（`{name}`）",
                 m["best"]["counts"][name], m["best"]["total"],
                 _pct(m["best"]["shares"][name]), _pct(m["worst"]["shares"][name]),
                 _points(m["best_less_worst"][name]), _pct(m["every"]["shares"][name])]
            )  # fmt: skip
    return hp.table(
        [*HEAD, "結果", "最強 10 名件數", "分母", "占比", "最弱 10 名占比",
         "差（百分點）", "全部可排名占比"],
        rows,
    )  # fmt: skip


def window_table(cells) -> list[str]:
    rows = []
    for key, cell in cells.items():
        for width, w in cell["windows"].items():
            count = w["windows"]
            rows.append(
                [*_title(key), width, count, width_samples(width, key[2]),
                 *(f"{w['negative'][b]}/{count}" for b in CAUSES),
                 *(f"{w['positive_difference'][r]}/{count}" for r in NEXT_MISS),
                 sum(r["crossing_trades"] for r in w["rows"]),
                 hp.THIN if w["thin"] or cell["thin"] else ""]
            )  # fmt: skip
    return hp.table(
        [*HEAD, "窗", "窗數", "每窗獨立樣本", *(f"{n}平均為負" for n in CAUSES.values()),
         *(f"`{r}` 最強多於最弱" for r in NEXT_MISS), "跨窗排除筆數", "標示"],
        rows,
    )  # fmt: skip


def width_samples(width: str, hold: int) -> int:
    return int(width) // hold


CHECK_NAMES = {
    "mean": "兩段平均夠負",
    "share_of_loss": "兩段占淨損夠多",
    "other_holds": "另外兩個 K 同方向",
    "windows": "探索段 60 日窗夠一致",
    "known_industry": "產業未知不超過上限",
    "share": "兩段占分母夠多",
    "over_worst": "兩段都明顯多於最弱 10 名",
}


def verdict_table(verdicts: Mapping[str, Any]) -> list[str]:
    rows = []
    for pool in POOLS:
        parts = verdicts[pool]
        for part, names in (("losses", CAUSES), ("misses", pp.MISS_REASONS)):
            for name, v in parts[part].items():
                failed = [CHECK_NAMES[c] for c, ok in v["checks"].items() if not ok]
                rows.append(
                    [hp.POOLS[pool], "賠錢" if part == "losses" else "漏選",
                     names[name], "符合" if v["met"] else "不符",
                     "、".join(failed) or "—", v["next"] if v["met"] else "不開"]
                )  # fmt: skip
    return hp.table(["池", "哪一邊", "原因", "預定標準", "沒過的條件", "接著"], rows)


def open_lines(found: Mapping[str, Any]) -> list[str]:
    names = {**CAUSES, **pp.MISS_REASONS}
    return [
        f"- {title}：不開"
        if found[side] is None
        else f"- {title}：{hp.POOLS[found[side]['pool']]}・"
        f"{names[found[side]['cause']]}，{found[side]['next']}"
        for side, title in (("losses", "賠錢"), ("misses", "漏選"))
    ]


def markdown(cells, verdicts, source: Mapping[str, Any]) -> str:
    checks = {cell["baseline_check"] for cell in cells.values()}
    samples = [
        [*_title(key), c["samples"]["matured"], c["samples"]["independent"],
         c["fills"]["due"], c["fills"]["bought"], _pct(c["fills"]["fill_rate"]),
         _pct(c["expectancy"], 2), _pct(c["max_drawdown"], 2),
         c["duplicates_left_out"], c["unsold"], c["top5"]["delayed"], c["top5"]["no_signal_close"],
         c["misses"]["no_return"], hp.THIN if c["thin"] else ""]
        for key, c in cells.items()
    ]  # fmt: skip
    return "\n".join(
        [
            f"# 失敗與漏選歸因（{TOOL} 第 {VERSION} 版，#{DESIGN}）",
            "",
            f"**{LABEL}。**",
            "",
            f"- 定義：[草案]({PROPOSAL})、[決定]({DECISION})",
            f"- `tool_commit` `{source['tool_commit']}`；`definitions_sha256` "
            f"`{source['definitions_sha256']}`",
            f"- 研究 DB：最新交易日 {source['latest']}，alembic `{source['alembic']}`；"
            f"成員表 sha256 `{'`、`'.join(source['members_sha256'])}`",
            "- 名單讀 `evidence/1842`，沒有重建；基準和 #1697 的同一格"
            + ("完全相同。" if checks == {"same"} else "**沒有全部核對**。"),
            "- 驗證段沒有輸出。60／120 日窗只是描述，不是樣本外。",
            "",
            "## 預定標準的結果",
            "",
            "符合只代表值得登記一個假設，不代表有效。",
            "",
            *verdict_table(verdicts),
            "",
            *open_lines(verdicts["open"]),
            "",
            "## 樣本",
            "",
            *hp.table(
                [*HEAD, "成熟名單日", "獨立樣本", "應買", "買進", "成交率", "淨期望",
                 "最大回撤", "重疊持有不計", "期末沒賣", "順延賣出", "沒有 T 收盤", "不能排名的檔次",
                 "標示"],
                samples,
            ),
            "",
            "## 賠錢的拆帳",
            "",
            *loss_tables(cells),
            "## 漏選原因",
            "",
            *miss_table(cells),
            "",
            "## 不重疊的窗",
            "",
            *window_table(cells),
            "",
        ]
    )  # fmt: skip


def write_tables(out: Path, cells) -> None:
    """``losses.csv``, ``misses.csv`` and ``windows.csv``: the report's
    numbers unrounded, one row per number's place."""

    def rows_to(name: str, rows: list[dict[str, Any]]) -> None:
        with (out / name).open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)

    losses, misses, windows = [], [], []
    for (segment, pool, hold), cell in cells.items():
        where = {"segment": segment, "pool": pool, "hold": hold}
        for group in GROUPS:
            for block in BLOCKS:
                g = cell[group]
                losses.append(
                    {**where, "group": group, "block": block, "trades": g["trades"],
                     "mean": g["means"][block], "losses": g["losses"],
                     "loss_mean": g["loss_means"][block],
                     "loss_share": g["loss_shares"][block], "worst": g["worst"][block]}
                )  # fmt: skip
        for name in OUTCOMES:
            m = cell["misses"]
            misses.append(
                {**where, "outcome": name,
                 **{f"{side}_{what}": m[side]["total"] if what == "total"
                    else m[side][what][name]
                    for side in ("best", "worst", "every")
                    for what in ("counts", "total", "shares")}}
            )  # fmt: skip
        for width, w in cell["windows"].items():
            for row in w["rows"]:
                windows.append(
                    {**where, "window": width,
                     **{k: row[k] for k in (
                         "start", "end", "independent", "trades", "crossing_trades",
                         "net", "losses", "loss_net", "list_dates",
                         "crossing_list_dates")},
                     **{f"mean_{b}": row["means"][b] for b in BLOCKS},
                     **{f"loss_share_{b}": row["loss_shares"][b] for b in BLOCKS},
                     **{f"best_{o}": row["best_shares"][o] for o in OUTCOMES},
                     **{f"difference_{o}": row["best_less_worst"][o]
                        for o in OUTCOMES}}
                )  # fmt: skip
    rows_to("losses.csv", losses)
    rows_to("misses.csv", misses)
    if windows:
        rows_to("windows.csv", windows)


# --- the command line -----------------------------------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"{TOOL}.py", description=__doc__)
    parser.add_argument("--db", required=True, help="the research DB (read only)")
    parser.add_argument("--out", required=True)
    parser.add_argument("--lists", required=True, help="evidence/1842")
    parser.add_argument("--evidence", help="evidence/1697, to check the baseline")
    parser.add_argument("--members", help=f"{ms.MEMBERS_NAME} (default: beside the DB)")
    parser.add_argument("--members-later", help=f"{iml.TABLE_NAME}, once pinned")
    parser.add_argument("--segment", choices=SEGMENTS, action="append")
    parser.add_argument("--pool", choices=POOLS, action="append")
    parser.add_argument("--hold", choices=HOLDS, type=int, action="append")
    parser.add_argument("--force", action="store_true", help="redo the cells asked for")
    parser.add_argument("--min-free-gb", type=float, default=bb.MIN_FREE_GB)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(sys.argv[1:] if argv is None else argv)
    db = Path(args.db)
    members = Path(args.members) if args.members else ms.members_path(db)
    problems = lib._load("exit_research").refusals(db, args.min_free_gb)
    later = Path(args.members_later) if args.members_later else None
    problems += ms.members_problems(members) + later_problems(later)
    if problems:
        print(json.dumps({"refused": problems}, ensure_ascii=False))
        return 2
    different = run(
        db,
        Path(args.out),
        Path(args.lists),
        Path(args.evidence) if args.evidence else None,
        members,
        later,
        args.segment or SEGMENTS,
        args.pool or POOLS,
        args.hold or HOLDS,
        args.force,
        progress=lambda text: print(text, file=sys.stderr, flush=True),
    )
    print(json.dumps({"out": args.out, "baseline_differs": different}))
    return 3 if different else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
