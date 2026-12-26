"""Is the short pool's top 5 less its pool the work of a few stocks?  (#1926,
#1314 item 144)

只列不判: a description of the explore segment, already seen, never a test.
Nothing is registered and there is no option for another segment, pool or
definition.  The definitions were fixed before any stock's return was read
(``PROPOSAL``, ``DECISION``).

The batch is #1905's (``rank_ablation.batch_of``): the list dates whose 20th
session is in the segment, bought at T+1's open, sold after 5, 10 and 20
sessions.  A stock's contribution is, over the list dates,

    (its weight in the list − its weight in the pool) × its net return

each side in equal weights over what it could buy, so the contributions add up
to the published 對同池（每筆）.  The concentration is the sum of the squared
shares of the absolute contributions (HHI), held against ``PATHS`` lists drawn
at random from the same pool, twice over:

- ``daily`` (甲): each list date draws anew;
- ``spell`` (乙): a stock draws once for each unbroken stay in the pool.

First ``inventory.json`` and ``inventory.md``: how often each list keeps a name
from the list date before and how many names it ever holds, without a return
(``--ranks`` stops there).  Then the batch must be ``evidence/1905``'s and
``evidence/1917``'s, the published figures theirs, and the stocks add up to the
days; any difference stops the run.

The outputs carry no clock (``timings.json`` apart), so a rerun is
byte-identical.  Read only, refused as ``backtest_baseline``.
"""

from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import math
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
import portfolio_research as pr  # noqa: E402
import rank_ablation as ra  # noqa: E402
import simple_baselines as sb  # noqa: E402

VERSION = 1
DESIGN = "1926"
TOOL = "pool_gap_concentration"
_ISSUE = "https://github.com/YiCheng0608/stock-lab/issues/1926#issuecomment-"
PROPOSAL = _ISSUE + "8100932893"
DECISION = _ISSUE + "8100966525"
LABEL = "只列不判，探索段看過，不能當成樣本外證據"
HOLDS, TOP = mb.HOLDS, mb.TOP
SEGMENT, POOL, MAIN = "explore", "short_pool", 5
SEED, PATHS = 1314, 199
CONTROLS = ("daily", "spell")
# The 95th percentile of 199 values is the 190th from the smallest:
# (199 + 1) × 0.95, no interpolation.
P95, P05, P50 = 190, 10, 100
WIDTHS = (60, 120)
TOLERANCE = 1e-12  # of a return (1e-10 percentage points)
# docs/spec/backtest_data.md「名次拆解的結果」, percentage points a trade.
PUBLISHED = {5: 0.03, 10: 0.08, 20: 0.13}
LARGEST = (1, 5, 10)


class ConcentrationError(Exception):
    """The run does not hold what the definitions promise."""


# --- the lists ---------------------------------------------------------------------------


def draw_key(control: str, path: int, day: date, name: int) -> bytes:
    """The place of a name in a draw: the smallest are taken.  ``day`` is the
    list date (``daily``) or the first list date of the stay (``spell``)."""

    text = f"{SEED}:{control}:{path}:{day.isoformat()}:{name}"
    return hashlib.sha256(text.encode()).digest()


def stays(days: Sequence[date], pools: Sequence[Sequence[int]]) -> list[dict]:
    """Per list date {name: the first list date of its unbroken stay}: absent
    from one list date, whatever the reason, and the next stay is a new one."""

    out: list[dict[int, date]] = []
    before: dict[int, date] = {}
    for day, names in zip(days, pools, strict=True):
        if len(set(names)) != len(names):
            raise ConcentrationError(f"{day}: a name twice in the pool")
        before = {name: before.get(name, day) for name in names}
        out.append(before)
    return out


def drawn(
    control: str,
    path: int,
    days: Sequence[date],
    pools: Sequence[Sequence[int]],
    since: Sequence[Mapping[int, date]],
    sizes: Sequence[int],
) -> list[list[int]]:
    """One random list: ``sizes`` names of each date's pool."""

    out = []
    known: dict[tuple[int, date], bytes] = {}
    for day, names, first, size in zip(days, pools, since, sizes, strict=True):
        if control == "daily":
            keys = {name: draw_key(control, path, day, name) for name in names}
        else:
            keys = {}
            for name in names:
                stay = (name, first[name])
                if stay not in known:
                    known[stay] = draw_key(control, path, first[name], name)
                keys[name] = known[stay]
        out.append(sorted(names, key=lambda name: (keys[name], name))[:size])
    return out


def persistence(chosen: Sequence[Sequence[int]]) -> dict[str, float]:
    """Of the places from the second list date on, those whose name was on the
    list of the list date before; and the names ever listed."""

    later = sum(len(names) for names in chosen[1:])
    kept = sum(len(set(a) & set(b)) for a, b in zip(chosen, chosen[1:]))
    return {
        "stays": kept / later if later else None,
        "names": len({name for names in chosen for name in names}),
    }


def ordered(values: Sequence[float]) -> dict[str, float]:
    ranked = sorted(values)
    if len(ranked) != PATHS:
        raise ConcentrationError(f"{len(ranked)} paths, not {PATHS}")
    return {
        "lowest": ranked[0],
        "p05": ranked[P05 - 1],
        "median": ranked[P50 - 1],
        "p95": ranked[P95 - 1],
        "highest": ranked[-1],
    }


# --- the contributions ---------------------------------------------------------------------


def contributions(
    chosen: Sequence[Sequence[int]], returns: Sequence[Mapping[int, float]]
) -> dict[str, Any]:
    """``returns``: per list date the net return of every name of the pool that
    could be bought.  Both sides hold in equal weights what they could buy; a
    date the list bought nothing on has no difference and is counted."""

    mine: dict[int, float] = {}
    pools: dict[int, float] = {}
    gaps, skipped = [], 0
    for names, found in zip(chosen, returns, strict=True):
        bought = [name for name in names if name in found]
        if not bought:
            skipped += 1
            continue
        for name in bought:
            mine[name] = mine.get(name, 0.0) + found[name] / len(bought)
        for name, value in found.items():
            pools[name] = pools.get(name, 0.0) + value / len(found)
        gaps.append(
            math.fsum(found[name] for name in bought) / len(bought)
            - math.fsum(found.values()) / len(found)
        )
    days = len(gaps)
    stocks = {
        name: (mine.get(name, 0.0) / days, value / days)
        for name, value in sorted(pools.items())
    }
    by_stock = math.fsum(a - b for a, b in stocks.values())
    by_day = math.fsum(gaps) / days if days else 0.0
    if abs(by_stock - by_day) > TOLERANCE:
        raise ConcentrationError(
            f"the stocks add up to {by_stock!r}, the days to {by_day!r}"
        )
    return {
        "days": days,
        "days_without_a_buy": skipped,
        "gap": by_day,
        "left_over": by_day - by_stock,
        "stocks": stocks,
    }


def concentration(stocks: Mapping[int, tuple[float, float]]) -> float | None:
    """HHI of the absolute contributions; None when they are all 0."""

    sizes = [abs(a - b) for a, b in stocks.values()]
    whole = math.fsum(sizes)
    return math.fsum((v / whole) ** 2 for v in sizes) if whole > 0 else None


def shape(found: Mapping[str, Any]) -> dict[str, Any]:
    """How the contributions are spread; nothing is taken out of the result."""

    values = [a - b for a, b in found["stocks"].values()]
    sizes = sorted((abs(v) for v in values), reverse=True)
    whole, hhi = math.fsum(sizes), concentration(found["stocks"])
    return {
        "stocks": len(values),
        "positive": sum(v > 0 for v in values),
        "negative": sum(v < 0 for v in values),
        "zero": sum(v == 0 for v in values),
        "positive_sum": math.fsum(v for v in values if v > 0),
        "negative_sum": math.fsum(v for v in values if v < 0),
        "absolute_sum": whole,
        "hhi": hhi,
        "as_many_equal_stocks": None if hhi is None else 1 / hhi,
        "largest_share": {
            str(n): math.fsum(sizes[:n]) / whole if whole > 0 else None for n in LARGEST
        },
    }


def held_against(
    chosen: Sequence[Sequence[int]],
    paths: Mapping[str, Sequence[Sequence[Sequence[int]]]],
    returns: Sequence[Mapping[int, float]],
) -> dict[str, Any]:
    """The list's HHI beside each control's; a path without one is kept as
    None and leaves the control undefined (``answer``)."""

    out: dict[str, Any] = {
        "list": concentration(contributions(chosen, returns)["stocks"])
    }
    for control, drawn_lists in paths.items():
        values = [
            concentration(contributions(one, returns)["stocks"]) for one in drawn_lists
        ]
        missing = sum(value is None for value in values)
        out[control] = {
            "undefined": missing,
            **({} if missing else ordered(values)),
            "values": values,
        }
    return out


def answer(found: Mapping[str, Any]) -> str:
    """What the 5-session HHI changes; equal is not above."""

    if found["list"] is None or any(found[c]["undefined"] for c in CONTROLS):
        return "not_enough"
    daily, spell = (found["list"] > found[c]["p95"] for c in CONTROLS)
    if daily and spell:
        return "above_both"
    return "above_daily" if daily else "above_spell" if spell else "above_neither"


def windows_of(count: int, width: int) -> list[tuple[int, int]]:
    """Whole windows of list dates end to end from the first; the rest at the
    end makes none."""

    return [(at, at + width) for at in range(0, count - width + 1, width)]


# --- the trades ------------------------------------------------------------------------------


def split_costs(net: float) -> tuple[float, float, float]:
    """(before costs, fees and tax, slippage) of a trade's net return: the fees
    on the unslipped prices first, the slippage the rest."""

    gross = (1 + net) / mb.cost_factor() - 1
    fees_only = (1 + gross) * (1 - pr.FEE - pr.TAX) / (1 + pr.FEE) - 1
    return gross, fees_only - gross, net - fees_only


def side_of(
    chosen: Sequence[Sequence[int]],
    returns: Sequence[Mapping[int, float]],
    bought_at: Sequence[int],
    days: Sequence[int],
) -> dict[str, Any]:
    """One side's trades on the dates ``days``.  The four parts are the mean of
    the dates' means, as the gap is; the win rate and the tail are over trades."""

    parts, trades, keys = [], [], []
    for at in days:
        found = returns[at]
        values = [found[name] for name in chosen[at] if name in found]
        split = [split_costs(value) for value in values]
        parts.append([statistics.fmean(one) for one in zip(*split)])
        trades += values
        keys += [(bought_at[at], name) for name in chosen[at] if name in found]
    gross, fees, slippage = (statistics.fmean(one) for one in zip(*parts))
    apart = ra.apart(keys, max(HOLDS))
    return {
        "gross": gross,
        "fees_and_tax": fees,
        "slippage": slippage,
        "net": gross + fees + slippage,
        "every": bb.trade_block(trades),
        "not_overlapping": sum(apart),
        "names": len({name for _, name in keys}),
    }


def reproduced(
    batch: Mapping[str, Any], rows: Sequence[Sequence[Any]], evidence: Path
) -> dict[str, float]:
    """The list's batch is #1905's and #1917's, to the last bit; the published
    figure of every hold."""

    folder = evidence / "1905/run1/batch"
    mine = [",".join(map(str, row)) for row in rows]
    theirs = (folder / f"{SEGMENT}.csv").read_text(encoding="utf-8").splitlines()[1:]
    if mine != theirs:
        raise ConcentrationError("the list's trades are not #1905's")
    stored = ec.read_json(folder / f"{SEGMENT}.json")
    held = json.loads(json.dumps(batch))
    if {k: stored.get(k) for k in held} != held:
        raise ConcentrationError("the list's batch is not #1905's")
    other = ec.read_json(evidence / "1917/run1/batch" / f"{SEGMENT}-{POOL}.json")
    found = {}
    for hold in HOLDS:
        less = held["holds"][str(hold)]["less_pool"]
        if other["methods"]["list"]["holds"][str(hold)]["less_pool"] != less:
            raise ConcentrationError(f"K={hold}: the pool's gap is not #1917's")
        found[str(hold)] = less["main"]["mean"]
    return found


def published(gaps: Mapping[str, float]) -> None:
    for hold, value in PUBLISHED.items():
        if round(gaps[str(hold)] * 100, 2) != value:
            raise ConcentrationError(f"K={hold}: not the published {value:+.2f}")


# --- the definitions --------------------------------------------------------------------------


def definitions() -> dict[str, Any]:
    own = [
        draw_key, stays, drawn, persistence, ordered, contributions, concentration,
        shape, held_against, answer, windows_of, split_costs, side_of, prepared,
        returns_of,
    ]  # fmt: skip
    imported = [
        ra.batch_of, ra.valued, ra.apart, sb.batch_return, bb.tradable_picks,
        bb.exit_quote, bb.last_bars, bb.variant_span, hg.due_names, pr.simulate,
        pr.buy_units, pr.sale_proceeds, mb.cost_factor,
    ]  # fmt: skip
    return {
        "version": VERSION,
        "design": DESIGN,
        "label": LABEL,
        "segment": SEGMENT,
        "pool": POOL,
        "main": MAIN,
        "holds": list(HOLDS),
        "top": TOP,
        "seed": SEED,
        "paths": PATHS,
        "controls": list(CONTROLS),
        "places": [P05, P50, P95],
        "widths": list(WIDTHS),
        "tolerance": TOLERANCE,
        "published": {str(k): v for k, v in PUBLISHED.items()},
        "costs": [pr.SLIPPAGE, pr.FEE, pr.TAX],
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


# --- the run ------------------------------------------------------------------------------------


def prepared(panel: lib.Panel, days: Sequence[bb.Day], ended, end: int):
    """The batch's list dates (session indexes), each one's pool without the
    names gone before the buy, the list, and the stays (of the pool as listed)."""

    position = {day: k for k, day in enumerate(panel.sessions)}
    pools = {position[d.day]: bb.selected_ids(d.short) for d in days}
    span = bb.variant_span(list(pools), end, max(HOLDS))
    if span is None:
        raise ConcentrationError("no list date holds 20 sessions in the segment")
    kept = span[0]
    gone: Counter = Counter()
    picks = bb.tradable_picks({s + 1: pools[s] for s in kept}, ended, gone)
    dates = [panel.sessions[s] for s in kept]
    return {
        "kept": kept,
        "dates": dates,
        "listed": [pools[s] for s in kept],
        "pools": [picks[s + 1] for s in kept],
        "list": [picks[s + 1][:TOP] for s in kept],
        "stays": stays(dates, [pools[s] for s in kept]),
        "gone": gone["gone_before_buy"],
        "gone_list": sum(hg.due_names(pools[s], s + 1, ended, TOP)[1] for s in kept),
    }


def paths_of(one: Mapping[str, Any], control: str) -> Iterator[list[list[int]]]:
    sizes = [len(names) for names in one["list"]]
    for path in range(1, PATHS + 1):
        yield drawn(control, path, one["dates"], one["pools"], one["stays"], sizes)


def inventory(
    one: Mapping[str, Any], paths: Mapping[str, Sequence[Any]]
) -> dict[str, Any]:
    sizes = [len(names) for names in one["listed"]]
    spells = {(n, s) for found in one["stays"] for n, s in found.items()}
    kept = one["kept"]
    out: dict[str, Any] = {
        "list_dates": len(kept),
        "first_list_date": one["dates"][0].isoformat(),
        "last_list_date": one["dates"][-1].isoformat(),
        "sessions_without_a_list": kept[-1] - kept[0] + 1 - len(kept),
        "pool": {
            "places": sum(sizes),
            "smallest": min(sizes),
            "median": statistics.median(sizes),
            "largest": max(sizes),
            "names": len({n for names in one["listed"] for n in names}),
            "stays": len(spells),
            "list_dates_a_stay": sum(sizes) / len(spells),
            "gone_before_buy": one["gone"],
        },
        "dates_under_top": sum(len(names) < TOP for names in one["list"]),
        "list": persistence(one["list"]),
    }
    for control, lists in paths.items():
        found = [persistence(chosen) for chosen in lists]
        out[control] = {
            key: ordered([block[key] for block in found]) for key in ("stays", "names")
        }
    return out


def returns_of(
    one: Mapping[str, Any], quote: Callable, end: int
) -> tuple[dict[int, list[dict[int, float]]], dict[int, dict[str, int]]]:
    """Per hold and list date the net return of every name of the pool that
    could be bought (the same names for every hold), and the counts."""

    kept = one["kept"]
    picks = {s + 1: names for s, names in zip(kept, one["pools"], strict=True)}
    found, counted, buys = {}, {}, None
    for hold in HOLDS:
        done = pr.simulate(picks, quote, kept[0] + 1, end, hold, None)
        counts: Counter = Counter(done.counts)
        by_date: dict[int, dict[int, float]] = {s + 1: {} for s in kept}
        for p in done.positions:
            by_date[p.bought][p.instrument_id] = sb.batch_return(p, quote, counts)
        keys = [(p.bought, p.instrument_id) for p in done.positions]
        buys = keys if buys is None else buys
        if keys != buys or len(set(keys)) != len(keys):
            raise ConcentrationError(f"K={hold}: not the same buys")
        found[hold] = [by_date[s + 1] for s in kept]
        counted[hold] = {
            "due": len(keys) + one["gone"] + counts["limit_up"] + counts["not_tradable"],
            "bought": len(keys),
            "limit_up": counts["limit_up"],
            "not_tradable": counts["not_tradable"],
            "gone_before_buy": one["gone"],
            "delayed": sum(p.how == "delayed" for p in done.positions),
            "valued_at_the_end": counts["valued_at_the_end"],
            "no_cash": counts["no_cash"],
        }  # fmt: skip
    return found, counted


def same_trades(one, rows, returns) -> None:
    """The pool's trades hold the list's own: same names, same returns."""

    mine = {
        (day.isoformat(), name): [returns[hold][at][name] for hold in HOLDS]
        for at, day in enumerate(one["dates"])
        for name in one["list"][at]
        if name in returns[MAIN][at]
    }
    theirs = {(day, name): list(values) for day, name, *values in rows}
    if mine.keys() != theirs.keys():
        raise ConcentrationError("the list's buys are not in the pool's")
    for key, values in mine.items():
        if any(abs(a - b) > TOLERANCE for a, b in zip(values, theirs[key])):
            raise ConcentrationError(f"{key}: the list's return is not the pool's")


def run(
    db: Path,
    out: Path,
    lists: Path,
    evidence: Path,
    first_t: date = bb.FIRST_T,
    ranks_only: bool = False,
    progress: Callable[[str], None] = lambda text: None,
) -> dict[str, Any] | None:
    """``evidence`` holds the folders ``1905`` and ``1917``.  ``ranks_only``
    stops after the inventory: no price after T is read."""

    folders = (lists, evidence / "1905", evidence / "1917")
    if any(out.resolve().is_relative_to(f.resolve()) for f in folders):
        raise ConcentrationError("--out is inside an evidence directory (read only)")
    if out.exists() and any(out.iterdir()):
        raise ConcentrationError("--out is not empty; use a new one")
    timings, started = {}, time.monotonic()

    def lap(name: str) -> None:
        timings[name] = time.monotonic() - started - sum(timings.values())
        progress(f"{name}: {timings[name]:.0f} s")

    copy = pr.copy_facts(db)
    source = {
        "latest": copy["latest"],
        "alembic": copy["alembic"],
        "first_t": first_t.isoformat(),
        "definitions_sha256": definitions_sha256(),
        "tool_commit": lib._load("explore_research").tool_commit(),
        "lists_1842_sha256": mb.verify_lists(lists),
        "evidence_1905_sha256": mg.verify_1875(
            evidence / "1905", [f"run1/batch/{SEGMENT}.{kind}" for kind in ("csv", "json")]
        ),
        "evidence_1917_sha256": mg.verify_1875(
            evidence / "1917", [f"run1/batch/{SEGMENT}-{POOL}.json"]
        ),
    }  # fmt: skip
    out.mkdir(parents=True, exist_ok=True)
    market, statuses = ec.load_market(db, out, first_t)
    panel = market.panel
    lap("load_market")
    days = mb.days_of(
        ec.read_json(lists / mb.LISTS / f"{SEGMENT}.json")["days"], SEGMENT
    )
    ended = bb.last_bars(panel, statuses)
    end = bb.segment_end(
        panel.sessions, next(s for s in bb.SEGMENTS if s.key == SEGMENT)
    )
    one = prepared(panel, days, ended, end)
    paths = {control: list(paths_of(one, control)) for control in CONTROLS}
    counted = inventory(one, paths)
    ec.write_json(out / "inventory.json", {"source": source, **counted})
    text = "\n".join(inventory_lines(counted))
    (out / "inventory.md").write_text(text + "\n", encoding="utf-8")
    progress(text)  # before any return
    lap("lists")
    result = None
    if not ranks_only:
        quote = mg.remembered(bb.exit_quote(market, ended))
        batch, rows = ra.batch_of(market, days, statuses, end, quote)
        gaps = reproduced(batch, rows, evidence)
        published(gaps)
        returns, fills = returns_of(one, quote, end)
        same_trades(one, rows, returns)
        lap("trades")
        result = {"source": source, "label": LABEL, "inventory": counted}
        result |= measured(one, paths, returns, fills, batch, gaps)
        lap("contributions")
        ec.write_json(out / "result.json", result)
        write_stocks(out / "stocks.csv", one, returns, market.listings)
        (out / "summary.md").write_text(markdown(result), encoding="utf-8")
    peak = lib._load("backtest_research").peak_memory_gb()
    ec.write_json(
        out / "timings.json",
        {
            **{key: round(value, 1) for key, value in timings.items()},
            "elapsed": round(time.monotonic() - started, 1),
            "peak_memory_gb": None if peak is None else round(peak, 2),
        },
    )
    return result


def measured(one, paths, returns, fills, batch, gaps) -> dict[str, Any]:
    chosen, holds = one["list"], {}
    bought_at = [s + 1 for s in one["kept"]]
    for hold in HOLDS:
        found, key = contributions(chosen, returns[hold]), str(hold)
        if abs(found["gap"] - gaps[key]) > TOLERANCE:
            raise ConcentrationError(f"K={hold}: not the published gap")
        own = batch["holds"][key]
        with_buys = [
            at for at, names in enumerate(chosen)
            if any(name in returns[hold][at] for name in names)
        ]  # fmt: skip
        holds[key] = {
            "gap": found["gap"],
            "days": found["days"],
            "days_without_a_buy": found["days_without_a_buy"],
            "cash": 0.0,  # both sides in weights of what was bought
            "left_over": found["left_over"],
            "less_pool": own["less_pool"],
            "shape": shape(found),
            "hhi": held_against(chosen, paths, returns[hold]),
            "independent": len(one["kept"]) // hold,
            "list": {
                **side_of(chosen, returns[hold], bought_at, with_buys),
                "fills": {
                    name: own[name]
                    for name in ("due", "bought", "limit_up", "not_tradable",
                                 "gone_before_buy", "delayed", "valued_at_the_end")
                } | {"no_cash": 0},
            },
            "pool": {
                **side_of(one["pools"], returns[hold], bought_at, with_buys),
                "fills": fills[hold],
            },
        }  # fmt: skip
    windows = {}
    for width in WIDTHS:
        rows = []
        for a, b in windows_of(len(chosen), width):
            part = returns[MAIN][a:b]
            cut = {name: [lists[a:b] for lists in paths[name]] for name in CONTROLS}
            hhi = held_against(chosen[a:b], cut, part)
            for control in CONTROLS:
                hhi[control].pop("values")
            rows.append(
                {
                    "first": one["dates"][a].isoformat(),
                    "last": one["dates"][b - 1].isoformat(),
                    "gap": contributions(chosen[a:b], part)["gap"],
                    "hhi": hhi,
                }
            )
        windows[str(width)] = {
            "rows": rows,
            "dates_left_over": len(chosen) - width * len(rows),
        }
    return {
        "holds": holds,
        "answer": answer(holds[str(MAIN)]["hhi"]),
        "windows": windows,
    }


def write_stocks(path: Path, one, returns, symbols: Mapping[int, str]) -> None:
    listed: Counter = Counter()
    pooled: Counter = Counter()
    for names, found in zip(one["list"], returns[MAIN], strict=True):
        listed.update(name for name in names if name in found)
        pooled.update(found.keys())  # a mapping would add its values
    rows = []
    for hold in HOLDS:
        found = contributions(one["list"], returns[hold])["stocks"]
        whole = math.fsum(abs(a - b) for a, b in found.values())
        for name, (a, b) in sorted(
            found.items(), key=lambda item: (item[1][1] - item[1][0], item[0])
        ):
            share = abs(a - b) / whole if whole > 0 else None
            rows.append(
                [hold, symbols.get(name, name), name, listed[name], pooled[name],
                 a, b, a - b, share]
            )  # fmt: skip
    mg.write_rows(
        path,
        ["hold", "symbol", "instrument_id", "list_buys", "pool_buys",
         "list_part", "pool_part", "contribution", "absolute_share"],
        rows,
    )  # fmt: skip


# --- the report ------------------------------------------------------------------------------------

NAMES = {
    "list": "現行前 5 名",
    "daily": "甲（每天重抽）",
    "spell": "乙（連續在池只抽一次）",
}
ANSWERS = {
    "above_both": "同時高於甲、乙的第 95 百分位：之後和同池比較時要附逐股敏感度表",
    "above_daily": "高於每日隨機，沒有高於連續持有的隨機；兩種對照的重複比例一個太少、"
    "一個太多，分不出是連續選同一檔還是真的集中，沿用現表",
    "above_spell": "只高於乙的第 95 百分位：沒有同時高於兩種，沿用現表",
    "above_neither": "甲、乙的第 95 百分位都沒有超過：沿用現表",
    "not_enough": "資料不足，不採用，記缺口",
}
NOTES = (
    "逐股貢獻是「同一批、同樣價格」的配對帳，不是可以交易的組合；"
    "把某幾檔的貢獻扣掉不是績效。",
    "每一邊的權重只分給買得到的股票，所以現金項是 0；沒買到的只計筆數。",
    "隨機名單只當尺，不是策略；高於第 95 百分位不是顯著性檢定。",
    "甲的重複比例比現行低、乙比現行高，現行在中間（見盤點）。",
    "現行名次用到 5 日報酬絕對值，會選到波動比較大的股票，逐股貢獻的絕對值本來就"
    "比較大：同時高於兩種也只能說比隨機名單集中，不能說原因是選股好壞。",
    "10、20 日與 60／120 個名單日的窗只列，不拿來做決定。",
)


def inventory_lines(found: Mapping[str, Any]) -> list[str]:
    pool, pct = found["pool"], ec._pct

    def spread(block: Mapping[str, float], text: Callable) -> str:
        return f"{text(block['median'])}（{text(block['p05'])}～{text(block['p95'])}）"

    rows = [
        [NAMES["list"], pct(found["list"]["stays"], 1), found["list"]["names"]],
        *(
            [NAMES[c], spread(found[c]["stays"], lambda v: pct(v, 1)),
             spread(found[c]["names"], str)]
            for c in CONTROLS
        ),
    ]  # fmt: skip
    return [
        f"- 名單日 {found['list_dates']} 個（{found['first_list_date']}～"
        f"{found['last_list_date']}），中間沒有名單的交易日 "
        f"{found['sessions_without_a_list']} 天；名單不到 {TOP} 檔的 "
        f"{found['dates_under_top']} 天",
        f"- 同池每天 {pool['smallest']}～{pool['largest']} 檔（中位數 "
        f"{pool['median']:g}），出現過 {pool['names']} 檔、{pool['stays']} 段連續在池，"
        f"平均一段 {pool['list_dates_a_stay']:.2f} 個名單日；買進前已下市 "
        f"{pool['gone_before_buy']} 檔次",
        "",
        *hp.table(
            ["名單", "前一個名單日也在名單上", "出現過的檔數"],
            rows,
        ),
        "",
        f"甲、乙是 {PATHS} 條路徑的中位數（第 5～95 百分位）。",
    ]


def _hhi(value: float | None) -> str:
    return "—" if value is None else f"{value:.5f}"


def hhi_table(holds: Mapping[str, Any]) -> list[str]:
    rows = []
    for hold, block in holds.items():
        hhi = block["hhi"]
        rows.append(
            [hold, _hhi(hhi["list"]),
             *(_hhi(hhi[c].get(k)) for c in CONTROLS for k in ("median", "p95", "highest"))]
        )  # fmt: skip
    return hp.table(
        ["K", "現行", "甲：中位數", "甲：第 95 百分位", "甲：最高", "乙：中位數",
         "乙：第 95 百分位", "乙：最高"],
        rows,
    )  # fmt: skip


def shape_table(holds: Mapping[str, Any]) -> list[str]:
    rows = []
    for hold, block in holds.items():
        s = block["shape"]
        rows.append(
            [hold, f"{100 * block['gap']:+.4f}", s["stocks"],
             f"{s['positive']}／{s['negative']}／{s['zero']}",
             f"{100 * s['positive_sum']:+.4f}", f"{100 * s['negative_sum']:+.4f}",
             "—" if s["hhi"] is None else f"{s['as_many_equal_stocks']:.0f}",
             *(ec._pct(s["largest_share"][str(n)], 1) for n in LARGEST),
             f"{block['cash']:g}", f"{100 * block['left_over']:.0e}"]
        )  # fmt: skip
    return hp.table(
        ["K", "對同池（每筆，百分點）", "檔數", "正／負／零", "正的合計", "負的合計",
         "相當於幾檔一樣大", *(f"最大 {n} 檔占絕對值" for n in LARGEST), "現金",
         "無法分攤（浮點）"],
        rows,
    )  # fmt: skip


def side_table(holds: Mapping[str, Any]) -> list[str]:
    points, pct, rows = ec._points, ec._pct, []
    for hold, block in holds.items():
        for side, label in (("list", NAMES["list"]), ("pool", "同池等權")):
            s = block[side]
            f, e = s["fills"], s["every"]
            rows.append(
                [hold, label, *(points(s[k]) for k in ("gross", "fees_and_tax", "slippage", "net")),
                 pct(e["win_rate"], 1), pct(e["tail_p05"]), pct(e["tail_mean"]),
                 f"{f['bought']}／{f['due']}（{pct(f['bought'] / f['due'], 1)}）",
                 f"{f['limit_up']}／{f['not_tradable']}／{f['gone_before_buy']}",
                 f"{f['delayed']}／{f['valued_at_the_end']}／{f['no_cash']}",
                 s["names"], s["not_overlapping"], block["independent"]]
            )  # fmt: skip
    return hp.table(
        ["K", "對象", "扣成本前", "手續費與稅", "滑價", "淨報酬", "勝率", "尾損 p05",
         "最差 5% 平均", "買進／應買", "沒買到：鎖漲停／不能買／已下市",
         "延後賣／段末計價／沒有現金", "檔數", "20 日內不重複的筆數", "獨立樣本"],
        rows,
    )  # fmt: skip


def window_table(windows: Mapping[str, Any]) -> list[str]:
    rows = [
        [width, f"{row['first']}～{row['last']}", ec._points(row["gap"]),
         _hhi(row["hhi"]["list"]), *(_hhi(row["hhi"][c].get("p95")) for c in CONTROLS)]
        for width, block in windows.items()
        for row in block["rows"]
    ]  # fmt: skip
    return hp.table(
        ["窗（名單日）", "起訖", "對同池（每筆，百分點）", "現行 HHI",
         "甲：第 95 百分位", "乙：第 95 百分位"],
        rows,
    )  # fmt: skip


def markdown(result: Mapping[str, Any]) -> str:
    source, holds = result["source"], result["holds"]
    left = "、".join(
        f"{width} 日窗 {block['dates_left_over']} 個"
        for width, block in result["windows"].items()
    )
    sections = {
        f"結果（只看 K＝{MAIN}）": [f"**{ANSWERS[result['answer']]}。**"],
        "HHI": hhi_table(holds),
        "逐股貢獻": shape_table(holds),
        "和同池等權並列（淨報酬四欄是各名單日平均的平均，百分點）": side_table(holds),
        "不看報酬的盤點": inventory_lines(result["inventory"]),
        f"60／120 個名單日的窗（K＝{MAIN}，從第一個名單日起接續、不重疊）": [
            *window_table(result["windows"]),
            "",
            f"尾端不滿一窗、不列的名單日：{left}。",
        ],
    }
    lines = [
        f"# 短線前 5 名對同池的差集不集中（{TOOL} 第 {VERSION} 版，#{DESIGN}）",
        "",
        f"**{LABEL}。**",
        "",
        f"- 定義：[草案]({PROPOSAL})、[決定]({DECISION})",
        f"- `tool_commit` `{source['tool_commit']}`；`definitions_sha256` "
        f"`{source['definitions_sha256']}`",
        f"- 研究 DB：最新交易日 {source['latest']}，alembic `{source['alembic']}`；"
        "只輸出探索段、短線池",
        "- 對帳：同一批和 #1905 逐筆相同、對同池和 #1917 相同，三個持有期都等於"
        "規格公布的數字；逐股加總等於逐日加總",
        *(f"- {note}" for note in NOTES),
        "",
    ]
    for title, body in sections.items():
        lines += [f"## {title}", "", *body, ""]
    return "\n".join(lines)


# --- the command line ----------------------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"{TOOL}.py", description=__doc__)
    parser.add_argument("--db", required=True, help="the research DB (read only)")
    parser.add_argument("--out", required=True, help="a new directory")
    parser.add_argument("--lists", required=True, help="evidence/1842 (read only)")
    parser.add_argument(
        "--evidence", required=True, help="the folder of 1905 and 1917 (read only)"
    )
    parser.add_argument(
        "--ranks", action="store_true", help="stop before any return is computed"
    )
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
                args.first,
                args.ranks,
                progress=lambda text: print(text, file=sys.stderr, flush=True),
            )
    except (
        ConcentrationError,
        ra.AblationError,
        mg.GapError,
        mb.MomentumError,
    ) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False))
        return 3
    print(json.dumps({"out": args.out}))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
