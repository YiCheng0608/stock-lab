"""Two fixed simple rules beside the rebuilt list, the simple momentum, the
pool and TAIEX (#1917, #1314 item 142).

只列不判: a description of two segments already seen, never a test.  Both
rules are 只拿來對照: their mechanisms were registered before and did not pass
(V2, V1).  The definitions were fixed before any return of the two was
computed (``PROPOSAL``, ``DECISION``).  Nothing is registered and there is no option for the validation or
reserve segments.

- ``reversal``: the return of the last 5 sessions, low first;
- ``low_vol``: ``round5_research.vol_60`` as it is, low first.

Both choose from the pool's own liquid universe as the simple momentum does
(``momentum_baseline.momentum_day``), the top 5, ties by
``portfolio_research.tie_break``.  One definition each, no option to change it.

``--ranks`` writes the rules' lists (``lists/<segment>.json``) and what can be
counted without a return (``inventory.json``, ``inventory.md``).  It reads no
price after T.  The whole run goes on to the returns, by #1875's own trades
engine, dates, money and costs; each cell's list, momentum and pool must first
be ``evidence/1875``'s, and the list's batch ``evidence/1905``'s:

- ``cells/``, ``daily/``: every method over each segment, and the daily
  differences of ``PAIRS`` with ``rank_ablation``'s block intervals;
- ``batch/``: each method's own buys, the same ones sold after 5, 10 and 20
  sessions.

The outputs carry no clock (``timings.json`` apart), so a rerun is
byte-identical.  Read only, refused as ``backtest_baseline``.
"""

from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import statistics
import sys
import time
from collections import Counter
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
import momentum_gap as mg  # noqa: E402
import perf_panel as pp  # noqa: E402
import portfolio_research as pr  # noqa: E402
import rank_ablation as ra  # noqa: E402
import round5_research as r5  # noqa: E402

VERSION = 1
DESIGN = "1917"
TOOL = "simple_baselines"
_ISSUE = "https://github.com/YiCheng0608/stock-lab/issues/1917#issuecomment-"
PROPOSAL = _ISSUE + "8092534586"
DECISION = _ISSUE + "8092613208"
NO_CASH = _ISSUE + "8093012059"
LABEL = mb.LABEL
HOLDS, SEGMENTS, MAIN, TOP = mb.HOLDS, mb.SEGMENTS, mb.MAIN, mb.TOP
REVERSAL = 5  # sessions
RULES = ("reversal", "low_vol")
MISSING = ("suspended_or_no_close", "short_history", "missing_in_window")
POOLS = tuple(MAIN)
METHODS = ("list", "momentum", *RULES, "pool")
TOPS = METHODS[:-1]
TAIEX = mb.TAIEX
# The list less each rule is concluded, at the short pool's K = 5 only.
CONCLUDED = tuple(("list", rule) for rule in RULES)
CONCLUDED_CELL = ("short_pool", 5)
# With #1896's list less momentum: three simple baselines beside one list.
FAMILY = len(CONCLUDED) + 1
PAIRS = (
    *CONCLUDED,
    ("list", "momentum"),
    *((name, "pool") for name in TOPS),
    *((name, TAIEX) for name in METHODS),
)


class BaselineError(Exception):
    """The run does not hold what the definitions promise."""


# --- the rules -----------------------------------------------------------------------


def reversal_5(item: lib.Series, at: int) -> float | None:
    """c[at] ÷ c[at − 5] − 1; missing when either end is suspended, missing or
    ≤ 0."""

    base = at - REVERSAL
    if base < 0 or item.is_suspended(base) or item.is_suspended(at):
        return None
    before, now = item.close[base], item.close[at]
    return now / before - 1.0 if before > 0 and now > 0 else None


def low_vol(item: lib.Series, at: int) -> float | None:
    return r5.vol_60(None, item, at)


VALUES: dict[str, tuple[Callable[[lib.Series, int], float | None], int]] = {
    "reversal": (reversal_5, REVERSAL),
    "low_vol": (low_vol, r5.VOL_WINDOW),
}


def value_of(rule: str, item: lib.Series, day: date) -> tuple[float | None, str]:
    """T's value, or None and why; only bars to T are read."""

    work, reach = VALUES[rule]
    at = item.position[day]
    if item.is_suspended(at) or not item.close[at] > 0:
        return None, "suspended_or_no_close"
    if at < reach:
        return None, "short_history"
    value = work(item, at)
    return (None, "missing_in_window") if value is None else (value, "")


def rules_day(panel: lib.Panel, taiex_days: Sequence[date], at: int):
    """{rule: {pool: the first ``DEPTH`` names}} on ``taiex_days[at]`` and the
    counts of the names not ranked, both rules on one universe."""

    average_days, floors = mb.floors()
    day = taiex_days[at]
    sessions = bb.window_sessions(taiex_days, at, average_days)
    liquid = bb.liquid_of(panel, sessions, average_days, min(floors.values()))
    ranked: dict[str, dict[str, list[int]]] = {}
    counts: dict[str, dict[str, dict[str, int]]] = {}
    for rule in RULES:
        values = {name: value_of(rule, panel.series[name], day) for name in liquid}
        ranked[rule], counts[rule] = {}, {}
        for pool, floor in floors.items():
            universe = [name for name, lots in liquid.items() if lots >= floor]
            known = [name for name in universe if values[name][0] is not None]
            known.sort(key=lambda name: (values[name][0], pr.tie_break(day, name)))
            ranked[rule][pool] = known[: mb.DEPTH]
            reasons = Counter(values[n][1] for n in universe if values[n][0] is None)
            cut = values[known[TOP - 1]][0] if len(known) >= TOP else None
            counts[rule][pool] = {
                "universe": len(universe),
                "ranked": len(known),
                **{reason: reasons.get(reason, 0) for reason in MISSING},
                "days_under_top": int(len(known) < TOP),
                # The 5th and the 6th share a value: the hash chose between them.
                "days_tied_at_the_cut": int(
                    len(known) > TOP and values[known[TOP]][0] == cut
                ),
            }
    return ranked, counts


def rules_lists(panel: lib.Panel, days: Sequence[bb.Day]) -> dict[str, Any]:
    """Each rule's rows as ``momentum_baseline.days_of`` reads them."""

    taiex_days = [day for day in panel.sessions if day in panel.index_close]
    position = {day: at for at, day in enumerate(taiex_days)}
    rows: dict[str, list[Any]] = {rule: [] for rule in RULES}
    totals = {rule: {pool: Counter() for pool in POOLS} for rule in RULES}
    for item in days:
        ranked, counts = rules_day(panel, taiex_days, position[item.day])
        for rule in RULES:
            rows[rule].append(
                [item.day.isoformat(), *(ranked[rule][pool] for pool in POOLS)]
            )
            for pool in POOLS:
                totals[rule][pool].update(counts[rule][pool])
    return {
        "days": rows,
        "coverage": {
            rule: {
                pool: {"list_dates": len(days), **totals[rule][pool]} for pool in POOLS
            }
            for rule in RULES
        },
    }


# --- what is counted without a return --------------------------------------------------


def top_sets(days: Sequence[bb.Day], pool: str) -> list[set[int]]:
    return [set(bb.selected_ids(getattr(d, bb._attr(pool)))[:TOP]) for d in days]


def shared(mine: Sequence[set[int]], other: Sequence[set[int]]) -> dict[str, Any]:
    counts = [len(a & b) for a, b in zip(mine, other, strict=True)]
    return {
        "mean_names": sum(counts) / len(counts),
        "none_share": counts.count(0) / len(counts),
    }


def ten_names_share(tops: Sequence[set[int]]) -> float:
    """The places the ten names listed most often take, of all the places."""

    counts = Counter(name for top in tops for name in top)
    return sum(n for _, n in counts.most_common(10)) / sum(counts.values())


def inventory(
    lists: Mapping[str, Sequence[bb.Day]], coverage: Mapping[str, Any]
) -> dict[str, Any]:
    """Per pool: each rule's coverage, the names it shares with the others'
    top 5 and with the pool, and how often its own top 5 stays."""

    out: dict[str, Any] = {}
    for pool in POOLS:
        tops = {name: top_sets(days, pool) for name, days in lists.items()}
        whole = [
            set(bb.selected_ids(getattr(d, bb._attr(pool)))) for d in lists["list"]
        ]
        out[pool] = {
            rule: {
                "coverage": coverage[rule][pool],
                "distinct_names": len(set().union(*tops[rule])),
                "ten_names_share": ten_names_share(tops[rule]),
                "stays_next_day": shared(tops[rule][1:], tops[rule][:-1])["mean_names"],
                "with": {
                    **{o: shared(tops[rule], tops[o]) for o in tops if o != rule},
                    "pool": shared(tops[rule], whole),
                },
            }
            for rule in RULES
        }
    return out


NAMES = {
    "list": "現行名單",
    "momentum": "簡單動能",
    "reversal": "5 日反轉",
    "low_vol": "60 日低波動",
    "pool": "同池",
}


def inventory_markdown(found: Mapping[str, Mapping[str, Any]]) -> str:
    covered, overlaps = [], []
    for segment, pools in found.items():
        for pool, rules in pools.items():
            for rule, block in rules.items():
                head = [hp.SEGMENTS[segment], hp.POOLS[pool], NAMES[rule]]
                c = block["coverage"]
                covered.append(
                    [*head, c["list_dates"], c["list_dates"] - c["days_under_top"],
                     c["universe"], c["ranked"], *(c[reason] for reason in MISSING),
                     c["days_tied_at_the_cut"]]
                )  # fmt: skip
                others = [o for o in ("list", "momentum", *RULES, "pool") if o != rule]
                overlaps.append(
                    [*head,
                     *(f"{NAMES[o]} {block['with'][o]['mean_names']:.2f} 檔"
                       f"（{ec._pct(block['with'][o]['none_share'], 1)}）"
                       for o in others),
                     f"{block['stays_next_day']:.2f}", block["distinct_names"],
                     ec._pct(block["ten_names_share"], 1)]
                )  # fmt: skip
    lines = [
        "# 簡單規則基準：不看報酬的盤點（#1917）",
        "",
        "只讀 T 日收盤以前的資料，沒有算任何報酬。",
        "",
        "## 排得滿幾天、缺值與排除",
        "",
        *hp.table(
            ["段", "池", "規則", "名單日", "排得滿 5 檔的天數", "流動母體（檔次）",
             "排得出名次", "T 停牌或沒有收盤", "日線不夠長", "窗口內停牌或缺值",
             "第 5、6 名同值的天數"],
            covered,
        ),
        "",
        "## 每天前 5 名重疊幾檔（括號是完全不重疊的天數）",
        "",
        *hp.table(
            ["段", "池", "規則", "對象 1", "對象 2", "對象 3", "對象 4",
             "隔天還在的檔數", "全段出現過幾檔", "最常出現的 10 檔占名額"],
            overlaps,
        ),
        "",
    ]  # fmt: skip
    return "\n".join(lines)


# --- the returns -----------------------------------------------------------------------------


def listed_at(panel: lib.Panel, lists: Mapping[str, Sequence[bb.Day]], pool: str):
    """{method: {session index of T: ids}}; the pool is the list, uncut."""

    position = {day: k for k, day in enumerate(panel.sessions)}
    return {
        name: {
            position[d.day]: bb.selected_ids(getattr(d, bb._attr(pool)))
            for d in lists["list" if name == "pool" else name]
        }
        for name in METHODS
    }


def cell_of(
    market,
    lists: Mapping[str, Sequence[bb.Day]],
    statuses: Mapping[int, str],
    end: int,
    pool: str,
    hold: int,
    quote: Callable,
    expected: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, list[float]], list[date]]:
    """``expected``: #1875's cell.  Any difference from it stops the run before
    a rule is traded."""

    panel = market.panel
    ended = bb.last_bars(panel, statuses)
    names = listed_at(panel, lists, pool)
    span = bb.variant_span(list(names["list"]), end, hold)
    if span is None:
        raise BaselineError(f"no list date of {pool} is sold in the segment")
    kept, first, last = span
    dates = panel.sessions[first : last + 1]
    traded, gone = {}, {}

    def trade(name: str) -> None:
        top = None if name == "pool" else TOP
        picks = bb.tradable_picks(
            {s + 1: names[name][s] for s in kept}, ended, Counter()
        )
        traded[name] = mb.trade(picks, quote, first, last, hold, top)
        gone[name] = sum(
            hg.due_names(names[name][s], s + 1, ended, top)[1] for s in kept
        )

    for name in mb.TRADED:
        trade(name)
    problems = mg.against_1875(traded, gone, dates, first, expected)
    if problems:
        raise BaselineError(f"{pool} K={hold}: not #1875's cell: {problems[:10]}")
    for rule in RULES:
        trade(rule)
    methods = {}
    for name in METHODS:
        done, cut = traded[name], "pool" if name == "pool" else "top5"
        samples = pp.maturity(
            hg.list_days(lists["list" if name == "pool" else name], pool, cut),
            cut, list(panel.sessions), end, hold,
        )  # fmt: skip
        block = mb.method_block(done, gone[name], name != "pool", samples)
        methods[name] = {
            **block,
            "windows": mb.window_trades(done, dates, first),
            "tail": bb.trade_block([v for v in done.trades["net"] if v is not None]),
            "daily_mean": statistics.fmean(done.returns["net"]),
        }
    taiex = [ra.index_return(panel, s - 1, s) for s in range(first, last + 1)]
    series = {f"{n}_{c}": traded[n].returns[c] for n in METHODS for c in mb.COSTS}
    curves = {**series, **{f"{TAIEX}_{c}": taiex for c in mb.COSTS}}
    bound = mg.MEANINGFUL / hold
    pairs = {
        f"{a}-{b}": {
            **{
                cost: ra.intervals(
                    [x - y for x, y in zip(curves[f"{a}_{cost}"], curves[f"{b}_{cost}"], strict=True)],
                    hold, bound, FAMILY,
                )
                for cost in mb.COSTS
            },
            "windows": mb.paired(curves[f"{a}_net"], curves[f"{b}_net"], dates),
        }
        for a, b in PAIRS
    }  # fmt: skip
    return (
        {
            "pool": pool,
            "hold": hold,
            "first_session": dates[0].isoformat(),
            "last_session": dates[-1].isoformat(),
            "list_dates": len(kept),
            "bound": bound,
            "family": FAMILY,
            "methods": methods,
            "taiex": {
                **mb.curve_block(taiex),
                "daily_mean": statistics.fmean(taiex),
                "note": mb.REFERENCE,
            },
            "pairs": pairs,
        },
        {**series, TAIEX: taiex},
        dates,
    )


# --- the same buys, three holds ----------------------------------------------------------------


def batch_return(position, quote: Callable, counts: Counter) -> float:
    """``rank_ablation.valued``; a buy of an account whose cash was all locked
    in (its last names could not be sold) has no units, so its return is that
    of one unit of cash at the same prices and costs, and is counted."""

    if position.cost > 0:
        return ra.valued(position, counts)
    counts["no_cash"] += 1
    name = position.instrument_id
    if position.sold is None:
        counts["valued_at_the_end"] += 1
        price = position.mark
    else:
        q = quote(name, position.sold)
        price = q.open if position.how == "delayed" else q.close
    units = pr.buy_units(1.0, quote(name, position.bought).open)
    return pr.sale_proceeds(units, price) - 1.0


def batch_of(
    market,
    lists: Mapping[str, Sequence[bb.Day]],
    statuses: Mapping[int, str],
    end: int,
    pool: str,
    quote: Callable,
) -> tuple[dict[str, Any], list[list[Any]]]:
    """Each method's top 5 of the list dates whose 20th session is in the
    segment, bought once and sold after 5, 10 and 20 sessions: #1905's batch
    (``rank_ablation.batch_of``) for every method, against the one pool."""

    panel, longest = market.panel, max(HOLDS)
    ended = bb.last_bars(panel, statuses)
    names = listed_at(panel, lists, pool)
    span = bb.variant_span(list(names["list"]), end, longest)
    if span is None:
        raise BaselineError("no list date holds 20 sessions in the segment")
    kept, first, _ = span
    calendar = kept[-1] + min(HOLDS) - first + 1

    def simulated(name: str, hold: int):
        picks = bb.tradable_picks(
            {s + 1: names[name][s] for s in kept}, ended, Counter()
        )
        top = None if name == "pool" else TOP
        return pr.simulate(picks, quote, first, end, hold, top)

    against: dict[int, dict[int, float]] = {}
    for hold in HOLDS:
        by_date: dict[int, list[float]] = {}
        for p in simulated("pool", hold).positions:
            by_date.setdefault(p.bought, []).append(batch_return(p, quote, Counter()))
        against[hold] = {s: statistics.fmean(v) for s, v in by_date.items()}
    methods, rows = {}, []
    for name in TOPS:
        gone = sum(hg.due_names(names[name][s], s + 1, ended, TOP)[1] for s in kept)
        buys, table, holds = None, {}, {}
        for hold in HOLDS:
            done = simulated(name, hold)
            keys = [(p.bought, p.instrument_id) for p in done.positions]
            buys = keys if buys is None else buys
            if keys != buys:
                raise BaselineError(f"{name} K={hold}: not the same buys")
            counts: Counter = Counter(done.counts)
            returns = [batch_return(p, quote, counts) for p in done.positions]
            mine: dict[int, list[float]] = {}
            for key, value in zip(keys, returns):
                table.setdefault(key, {})[hold] = value
                mine.setdefault(key[0], []).append(value)
            net = statistics.fmean(returns)
            gross = statistics.fmean((1 + v) / mb.cost_factor() - 1 for v in returns)
            daily = {s: statistics.fmean(v) for s, v in sorted(mine.items())}
            curve = pr.daily_returns(done.equity)[:calendar]
            holds[str(hold)] = {
                "not_due": sum(s + hold > end for s in names[name]),
                "left_out_for_the_batch": sum(s + hold <= end for s in names[name])
                - len(kept),
                "due": len(keys) + gone + counts["limit_up"] + counts["not_tradable"],
                "bought": len(keys),
                "limit_up": counts["limit_up"],
                "not_tradable": counts["not_tradable"],
                "gone_before_buy": gone,
                "delayed": sum(p.how == "delayed" for p in done.positions),
                "valued_at_the_end": counts["valued_at_the_end"],
                "no_cash": counts["no_cash"],
                "independent": len(kept) // hold,
                "every": bb.trade_block(returns),
                "apart": bb.trade_block(
                    [v for v, keep in zip(returns, ra.apart(keys, longest)) if keep]
                ),
                "per_session": {
                    "gross": gross / hold,
                    "cost": (gross - net) / hold,
                    "net": net / hold,
                },
                "less_pool": ra.intervals(
                    [daily[s] - against[hold][s] for s in daily if s in against[hold]],
                    longest, mg.MEANINGFUL, 1,
                ),
                "less_taiex": ra.intervals(
                    [v - ra.index_return(panel, s - 1, s + hold - 1)
                     for s, v in daily.items()],
                    longest, mg.MEANINGFUL, 1,
                ),
                "daily_mean": statistics.fmean(curve),
                "max_drawdown": pr.max_drawdown(curve),
            }  # fmt: skip
        by_day: dict[int, list[Mapping[int, float]]] = {}
        for (bought, stock), found in table.items():
            by_day.setdefault(bought, []).append(found)
            rows.append(
                [panel.sessions[bought - 1].isoformat(), name, stock,
                 *(found[k] for k in HOLDS)]
            )  # fmt: skip
        base = min(HOLDS)
        methods[name] = {
            "holds": holds,
            # Per session held, after costs; a longer hold pays its round trip
            # less often (``per_session`` has the two apart).
            "per_session_less_5": {
                str(hold): ra.intervals(
                    [statistics.fmean(f[hold] / hold - f[base] / base for f in day)
                     for _, day in sorted(by_day.items())],
                    longest, mg.MEANINGFUL / base, 1,
                )
                for hold in HOLDS if hold != base
            },
        }  # fmt: skip
    return {
        "pool": pool,
        "list_dates": len(kept),
        "first_list_date": panel.sessions[kept[0]].isoformat(),
        "last_list_date": panel.sessions[kept[-1]].isoformat(),
        "methods": methods,
    }, rows


def against_1905(rows: Sequence[Sequence[Any]], path: Path) -> None:
    """The list's trades are the short pool's batch of #1905, one by one."""

    mine = [
        ",".join(map(str, [r[0], *r[2:]])) for r in rows if r[1] == "list"
    ]  # fmt: skip
    if mine != path.read_text(encoding="utf-8").splitlines()[1:]:
        raise BaselineError(f"the list's batch is not #1905's {path.name}")


# --- the definitions ---------------------------------------------------------------------------


def definitions() -> dict[str, Any]:
    own = [
        reversal_5, low_vol, value_of, rules_day, rules_lists, listed_at, cell_of,
        batch_return, batch_of,
    ]  # fmt: skip
    imported = [
        r5.vol_60, ra.interval, ra.intervals, ra.large, ra.small, ra.conclude,
        ra.valued, ra.apart, ra.index_return, mg.against_1875, pr.tie_break,
    ]  # fmt: skip
    return {
        "version": VERSION,
        "design": DESIGN,
        "proposal": PROPOSAL,
        "decision": DECISION,
        "label": LABEL,
        "rules": list(RULES),
        "reversal": REVERSAL,
        "vol_window": r5.VOL_WINDOW,
        "vol_ddof": r5.VOL_DDOF,
        "pairs": [list(pair) for pair in PAIRS],
        "concluded": [list(pair) for pair in CONCLUDED],
        "concluded_cell": list(CONCLUDED_CELL),
        "family": FAMILY,
        "meaningful": mg.MEANINGFUL,
        "alpha": mg.ALPHA,
        "power": mg.POWER,
        "momentum_baseline": mb.definitions_sha256(),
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


# --- the run --------------------------------------------------------------------------------


def run(
    db: Path,
    out: Path,
    lists: Path,
    evidence: Path,
    segments: Sequence[str] = SEGMENTS,
    pools: Sequence[str] = POOLS,
    holds: Sequence[int] = HOLDS,
    first_t: date = bb.FIRST_T,
    ranks_only: bool = False,
    jobs: int = 1,
    progress: Callable[[str], None] = lambda text: None,
) -> dict[tuple[str, str, int], dict[str, Any]]:
    """``evidence`` holds the folders ``1875`` and ``1905``.  ``ranks_only``
    stops after the lists and the inventory: no price after T is read."""

    folders = (lists, evidence / "1875", evidence / "1905")
    if any(out.resolve().is_relative_to(f.resolve()) for f in folders):
        raise BaselineError("--out is inside an evidence directory (read only)")
    if out.exists() and any(out.iterdir()):
        raise BaselineError("--out is not empty; use a new one")
    timings, started = {}, time.monotonic()
    names = [f"{s}-{p}-K{k}" for s in segments for p in pools for k in holds]
    read = [f"run1/momentum/{segment}.json" for segment in segments]
    copy = pr.copy_facts(db)
    source = {
        "latest": copy["latest"],
        "alembic": copy["alembic"],
        "first_t": first_t.isoformat(),
        "definitions_sha256": definitions_sha256(),
        "tool_commit": lib._load("explore_research").tool_commit(),
        "lists_1842_sha256": mb.verify_lists(lists),
    }
    if not ranks_only:
        read += [f"run1/cells/{name}.json" for name in names]
        if "short_pool" in pools:
            source["evidence_1905_sha256"] = mg.verify_1875(
                evidence / "1905", [f"run1/batch/{s}.csv" for s in segments]
            )
    source["evidence_1875_sha256"] = mg.verify_1875(evidence / "1875", read)
    out.mkdir(parents=True, exist_ok=True)
    market, statuses = ec.load_market(db, out, first_t)
    panel = market.panel
    timings["load_market"] = time.monotonic() - started
    found, listed = {}, {}
    for segment in segments:
        tick = time.monotonic()
        days = mb.days_of(
            ec.read_json(lists / mb.LISTS / f"{segment}.json")["days"], segment
        )
        theirs = ec.read_json(evidence / "1875" / "run1/momentum" / f"{segment}.json")
        momentum = mb.momentum_lists(panel, days)
        if momentum != {"days": theirs["days"], "coverage": theirs["coverage"]}:
            raise BaselineError(f"{segment}: not #1875's momentum lists")
        made = rules_lists(panel, days)
        ec.write_json(
            out / "lists" / f"{segment}.json",
            {"source": source, "segment": segment, **made},
        )
        listed[segment] = {
            "list": days,
            "momentum": mb.days_of(momentum["days"], segment),
            **{rule: mb.days_of(made["days"][rule], segment) for rule in RULES},
        }
        if len({tuple(d.day for d in one) for one in listed[segment].values()}) != 1:
            raise BaselineError(f"{segment}: the lists do not have the same dates")
        found[segment] = inventory(listed[segment], made["coverage"])
        timings[f"lists-{segment}"] = time.monotonic() - tick
        progress(f"{segment}: {len(days)} list dates")
    ec.write_json(out / "inventory.json", {"source": source, "segments": found})
    (out / "inventory.md").write_text(inventory_markdown(found), encoding="utf-8")
    cells, batches = {}, {}
    for segment in () if ranks_only else segments:
        tick = time.monotonic()
        end = bb.segment_end(
            panel.sessions, next(s for s in bb.SEGMENTS if s.key == segment)
        )
        asked = bb.exit_quote(market, bb.last_bars(panel, statuses))
        wanted = [(pool, hold) for pool in pools for hold in (*holds, None)]

        def one(at: int):
            pool, hold = wanted[at]
            quote = mg.remembered(asked)
            if hold is None:
                return batch_of(market, listed[segment], statuses, end, pool, quote)
            path = evidence / "1875/run1/cells" / f"{segment}-{pool}-K{hold}.json"
            return cell_of(
                market, listed[segment], statuses, end, pool, hold, quote,
                ec.read_json(path),
            )  # fmt: skip

        for (pool, hold), made in zip(wanted, ra.spread(one, len(wanted), jobs)):
            head = {"source": source, "segment": segment}
            if hold is None:
                batch, rows = made
                if pool == "short_pool":
                    against_1905(rows, evidence / "1905/run1/batch" / f"{segment}.csv")
                batches[segment, pool] = {**head, **batch}
                name = f"{segment}-{pool}"
                ec.write_json(out / "batch" / f"{name}.json", batches[segment, pool])
                mg.write_rows(
                    out / "batch" / f"{name}.csv",
                    ["list_date", "method", "instrument_id",
                     *(f"net_{k}" for k in HOLDS)],
                    rows,
                )  # fmt: skip
            else:
                cell, series, dates = made
                cells[segment, pool, hold] = {**head, **cell}
                name = f"{segment}-{pool}-K{hold}"
                ec.write_json(
                    out / "cells" / f"{name}.json", cells[segment, pool, hold]
                )
                mg.write_rows(
                    out / "daily" / f"{name}.csv",
                    ["date", *series],
                    [[d.isoformat(), *v] for d, *v in zip(dates, *series.values())],
                )
            progress(f"{name}: written")
        timings[f"cells-{segment}"] = time.monotonic() - tick
    if len(cells) == len(SEGMENTS) * len(POOLS) * len(HOLDS):
        write_report(out, cells, batches, found, source)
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


# --- the report --------------------------------------------------------------------------------

LABELS = {**NAMES, "pool": "同池等權", TAIEX: "加權指數"}
RESULTS = {
    "carries": "現行名單比較好，分得出而且夠大",
    "drags": "現行名單比較差，分得出而且夠大",
    "small": "可以排除有意義的差距",
    "unclear": "分不出來",
}
NOTES = (
    "兩條規則只拿來對照：同機制的 V2（反轉）、V1（低波動）登記過、探索段沒有通過。",
    "「規則 − 同池」不是規則的選股能力：規則是從流動母體選的，不是從池裡選的。",
    "「分不出來」不等於兩者一樣好；校正後區間不含 0、但不符合「夠大」的條件時，"
    "另外寫「方向分得出，不能說夠大」。",
    "「現行名單 − 簡單動能」只描述，結論照 #1896，不因這裡的校正改。",
    "只有短線池 K＝5 的「現行名單 − 規則」下結論；其他區間沒有校正，只描述。",
)


def direction(both: Mapping[str, Any]) -> bool:
    """The family's interval leaves 0 out with both block lengths (``DECISION``
    第 1 點): said beside 「分不出來」, which stays the category."""

    return all(
        "joint_low" in one and (one["joint_low"] > 0 or one["joint_high"] < 0)
        for one in both.values()
    )


def result_text(row: Mapping[str, Any]) -> str:
    text = RESULTS[row["result"]]
    if row["result"] == "unclear" and row["direction"]:
        text += "（方向分得出，不能說夠大）"
    return text


def scope_line(found, rule: str) -> str:
    """How few names a rule's result stands on (``DECISION`` 第 2 點)."""

    pool, _ = CONCLUDED_CELL
    parts = "、".join(
        f"{hp.SEGMENTS[s]}只出現過 {found[s][pool][rule]['distinct_names']} 檔、"
        f"最常出現的 10 檔占 {ec._pct(found[s][pool][rule]['ten_names_share'], 0)} 的名額"
        for s in SEGMENTS
    )
    return (
        f"「{NAMES[rule]}」的結論只適用於這個前 5 名，不能推到其他用同一種規則選出的"
        f"股票：{hp.POOLS[pool]}{parts}。"
    )


def verdicts(cells: Mapping[tuple[str, str, int], Mapping[str, Any]]):
    pool, hold = CONCLUDED_CELL
    explore, used = (cells[segment, pool, hold]["pairs"] for segment in SEGMENTS)
    out = []
    for a, b in CONCLUDED:
        one, other = (found[f"{a}-{b}"]["net"] for found in (explore, used))
        out.append(
            {
                "pool": pool,
                "hold": hold,
                "pair": [a, b],
                "result": ra.conclude(one, other, mg.MEANINGFUL / hold),
                "direction": direction(one),
                "explore": one,
                "used": other,
            }
        )
    return out


def _pair(a: str, b: str) -> str:
    return f"{LABELS[a]} − {LABELS[b]}"


def verdict_table(found) -> list[str]:
    rows = [
        [_pair(*v["pair"]), result_text(v),
         *(text for s in SEGMENTS for text in (
             ra._daily(v[s]["main"]["mean"]),
             ra._range(v[s]["main"], "joint_"), ra._range(v[s]["wide"], "joint_"))),
         v["explore"]["main"]["days"], v["explore"]["main"].get("joint_days_needed")]
        for v in found
    ]  # fmt: skip
    return hp.table(
        ["差（短線池 K＝5）", "結論", "探索段每日平均", "校正後區間",
         "校正後區間（60 日區塊）", "已用段每日平均", "校正後區間",
         "校正後區間（60 日區塊）", "探索段天數", "要多少交易日"],
        rows,
    )  # fmt: skip


def method_table(cells) -> list[str]:
    pct, rows = ec._pct, []
    for cell in cells:
        for name in METHODS:
            m = cell["methods"][name]
            f, tail, first = m["fills"], m["tail"], m["first"] or {}
            rows.append(
                [*mb.head(cell), LABELS[name], m["samples"]["matured"],
                 m["samples"]["independent"], f["due"], f["bought"],
                 pct(f["fill_rate"], 1),
                 f"{f['limit_up']}／{f['not_tradable']}／{f['gone_before_buy']}",
                 f"{first.get('trades', '—')}／{m['every']['trades']}",
                 pct(first.get("expectancy")), pct(m["every"]["expectancy_gross"]),
                 pct(m["every"]["expectancy"]), pct(tail["win_rate"], 1),
                 pct(tail["tail_p05"]), pct(tail["tail_mean"]),
                 ra._daily(m["daily_mean"]), pct(m["net"]["return"]),
                 pct(m["net"]["max_drawdown"]), pct(m["net"]["daily_stdev"])]
            )  # fmt: skip
        t = cell["taiex"]
        rows.append(
            [*mb.head(cell), LABELS[TAIEX], *["—"] * 13, ra._daily(t["daily_mean"]),
             pct(t["return"]), pct(t["max_drawdown"]), pct(t["daily_stdev"])]
        )  # fmt: skip
    return hp.table(
        ["段", "池", "K", "對象", "成熟名單日", "獨立樣本", "應買", "買進", "成交率",
         "沒買到：鎖漲停／不能買／已下市", "筆數：第一筆／全部", "淨期望（第一筆）",
         "期望（全部，成本前）", "淨期望（全部）", "勝率（全部）", "尾損 p05",
         "最差 5% 平均", "組合每日報酬", "組合報酬", "最大回撤", "每日報酬標準差"],
        rows,
    )  # fmt: skip


def pair_table(cells, cost: str) -> list[str]:
    rows = [
        [*mb.head(cell), _pair(a, b), ra._daily(main["mean"]), ra._range(main),
         ra._range(wide), ra._plain(main.get("detectable")),
         ra._plain(cell["bound"]), main.get("days_needed")]
        for cell in cells
        for a, b in PAIRS
        for main, wide in [
            [cell["pairs"][f"{a}-{b}"][cost][k] for k in ("main", "wide")]
        ]
    ]  # fmt: skip
    return hp.table(
        ["段", "池", "K", "差", "每日平均", "95% 區間", "95% 區間（60 日區塊）",
         "最小可偵測差距", "界線", "要多少交易日"],
        rows,
    )  # fmt: skip


def window_table(cells) -> list[str]:
    points, rows = ec._points, []
    for cell in cells:
        for a, b in PAIRS:
            for width, w in cell["pairs"][f"{a}-{b}"]["windows"].items():
                if not w["windows"]:
                    rows.append([*mb.head(cell), _pair(a, b), width, 0, *["—"] * 4])
                    continue
                rows.append(
                    [*mb.head(cell), _pair(a, b), width, w["windows"],
                     points(w["median"]),
                     f"{points(w['worst'])}（{w['worst_end']}）",
                     f"{w['wins']}/{w['windows']}",
                     f"{points(w['median_low'])}～{points(w['median_high'])}"]
                )  # fmt: skip
    return hp.table(
        ["段", "池", "K", "差", "窗", "窗數", "中位數", "最差窗（終點）", "贏的窗",
         "各起點中位數"],
        rows,
    )  # fmt: skip


def batch_tables(batches) -> dict[str, list[str]]:
    trades, left = [], []
    for (segment, pool), batch in batches.items():
        for name, found in batch["methods"].items():
            for hold, b in found["holds"].items():
                head = [hp.SEGMENTS[segment], hp.POOLS[pool], LABELS[name], hold]
                e, a, c = b["every"], b["apart"], b["per_session"]
                less = found["per_session_less_5"].get(hold)
                trades.append(
                    [*head, e["trades"], ec._pct(e["expectancy"]),
                     *(ra._daily(v) for v in (c["gross"], -c["cost"], c["net"])),
                     "—" if less is None else
                     f"{ra._daily(less['main']['mean'])}（{ra._range(less['main'])}）",
                     ec._pct(e["win_rate"], 1), ec._pct(e["tail_p05"]),
                     f"{a['trades']}／{ec._pct(a['expectancy'])}",
                     *(f"{ec._points(b[k]['main']['mean'])}"
                       f"（{ra._range(b[k]['main'], text=ec._points)}）"
                       for k in ("less_pool", "less_taiex")),
                     ec._pct(b["max_drawdown"]), b["independent"]]
                )  # fmt: skip
                left.append(
                    [*head, batch["list_dates"], b["not_due"],
                     b["left_out_for_the_batch"], b["due"], b["limit_up"],
                     b["not_tradable"], b["gone_before_buy"], b["bought"],
                     b["delayed"], b["valued_at_the_end"], b["no_cash"]]
                )  # fmt: skip
    return {
        "同一批買進，持有 5／10／20 日（只描述）": hp.table(
            ["段", "池", "對象", "K", "筆數", "每筆淨報酬", "每持有一日：扣成本前",
             "成本", "扣成本後", "扣成本後 − 5 日（95% 區間）", "勝率", "尾損 p05",
             "不重疊：筆數／每筆淨報酬", "對同池（每筆，95% 區間）",
             "對加權指數（每筆，95% 區間）", "組合最大回撤", "獨立樣本"],
            trades,
        ),
        "同一批：排除幾筆": hp.table(
            ["段", "池", "對象", "K", "共同名單日", "自己還沒到期",
             "為了同一批而不用", "應買", "鎖漲停", "停牌或沒有日線", "已下市", "買進",
             "延後賣", "段末以最後收盤計價", "子帳戶沒有現金"],
            left,
        )
        + ["", *(no_cash_lines(batches) or ["- 沒有子帳戶沒有現金的買進。"])],
    }  # fmt: skip


def no_cash_lines(batches) -> list[str]:
    """Where a buy of the batch had no cash behind it (``NO_CASH``)."""

    return [
        f"- 子帳戶沒有現金：{hp.SEGMENTS[segment]}、{hp.POOLS[pool]}、{LABELS[name]}、"
        f"K＝{hold} 有 {b['no_cash']} 筆。引擎裡這幾筆實際買不到（前一批全部賣不掉、"
        f"現金還沒回來），照同樣的買價、賣價與成本算每筆報酬（[決定]({NO_CASH})）。"
        for (segment, pool), batch in batches.items()
        for name, found in batch["methods"].items()
        for hold, b in found["holds"].items()
        if b["no_cash"]
    ]


def write_report(out: Path, cells, batches, found, source) -> None:
    ordered = [cells[s, p, k] for s in SEGMENTS for p in POOLS for k in HOLDS]
    concluded = verdicts(cells)
    ec.write_json(out / "verdict.json", {"source": source, "pairs": concluded})
    sections = {
        "結論（條件事先寫死）": [
            *verdict_table(concluded),
            "",
            *(f"- {scope_line(found, rule)}" for rule in RULES),
        ],
        "並列（整段）": method_table(ordered),
        "每日配對差，成本後（百分點，沒有校正）": pair_table(ordered, "net"),
        "每日配對差，成本前（百分點，沒有校正）": pair_table(ordered, "gross"),
        "60／120 日窗的複利報酬差（百分點，只描述）": window_table(ordered),
        **batch_tables(batches),
    }
    lines = [
        f"# 簡單規則基準（{TOOL} 第 {VERSION} 版，#{DESIGN}）",
        "",
        f"**{LABEL}。**",
        "",
        f"- 定義：[草案]({PROPOSAL})、[決定]({DECISION})",
        f"- `tool_commit` `{source['tool_commit']}`；`definitions_sha256` "
        f"`{source['definitions_sha256']}`",
        f"- 研究 DB：最新交易日 {source['latest']}，alembic `{source['alembic']}`；"
        "驗證段沒有輸出",
        "- 現行名單、同池與簡單動能：每一格都和 #1875 完全相同，短線池的同一批和 #1905 相同",
        f"- 校正後區間：{FAMILY} 個比較一起 95%（Bonferroni，含 #1896 的簡單動能）",
        *(f"- {note}" for note in NOTES),
        "",
    ]
    for title, table in sections.items():
        lines += [f"## {title}", "", *table, ""]
    lines += inventory_markdown(found).splitlines()[4:]
    (out / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


# --- the command line --------------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"{TOOL}.py", description=__doc__)
    parser.add_argument("--db", required=True, help="the research DB (read only)")
    parser.add_argument("--out", required=True, help="a new directory")
    parser.add_argument("--lists", required=True, help="evidence/1842 (read only)")
    parser.add_argument(
        "--evidence", required=True, help="the folder of 1875 and 1905 (read only)"
    )
    parser.add_argument(
        "--ranks", action="store_true", help="stop before any return is computed"
    )
    parser.add_argument("--segment", choices=SEGMENTS, action="append")
    parser.add_argument("--pool", choices=POOLS, action="append")
    parser.add_argument("--hold", type=int, choices=HOLDS, action="append")
    parser.add_argument("--jobs", type=int, choices=(1, 2, 3), default=1)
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
                db,
                Path(args.out),
                Path(args.lists),
                Path(args.evidence),
                args.segment or SEGMENTS,
                args.pool or POOLS,
                args.hold or HOLDS,
                args.first,
                args.ranks,
                args.jobs,
                progress=lambda text: print(text, file=sys.stderr, flush=True),
            )
    except (BaselineError, mg.GapError, mb.MomentumError) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False))
        return 3
    print(json.dumps({"out": args.out}))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
