"""Do the short top 5's repeats, and the names it shares with the candidate
pool's top 5, make the list better or worse?  (#1937, #1314 item 146)

只列不判: a description of two segments already seen, never a test.  Nothing
is registered and there is no option for a segment, pool or definition.  The
definitions were fixed before any return was read (``PROPOSAL``, ``DECISION``).

Two traits of a name on a list date, both known that evening from
``evidence/1842``'s stored lists:

- ``repeat`` (續榜): in the short pool's top 5 *as it is* on the list date
  before; never in the list a cut leaves.  The segment's first list date has
  none before: unknown, and nothing is taken out.
- ``dual`` (雙榜): in the candidate pool's top 5 of the same list date.

A cut takes every name of the trait out of that date's short pool and the next
ranks move up; the two cuts are never made together.  The top 5 as it is less
the top 5 of a cut, each day, on #1905's engine, intervals and conclusions
(``rank_ablation``), the two cuts together at 95 %.

Beside it, on #1905's same batch, each trait's part of 對同池（每筆）: over the
list dates, the sum of (a buy's net return − its pool's mean) ÷ the buys of
that date.  The parts add up to the published gap.  And what
each cut trades for what: the names it takes out and those that move up.

``--inventory`` counts names in the stored lists and stops: no database, no
price.  The whole run writes that first, then each cell must be
``evidence/1905``'s before a cut is traded; any difference stops the run.

The outputs carry no clock (``timings.json`` apart), so a rerun is
byte-identical.  Read only, refused as ``backtest_baseline``.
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
from datetime import date
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backtest_baseline as bb  # noqa: E402
import entry_compare as ec  # noqa: E402
import evidence_lib as lib  # noqa: E402
import hold_paired as hp  # noqa: E402
import momentum_baseline as mb  # noqa: E402
import momentum_gap as mg  # noqa: E402
import portfolio_research as pr  # noqa: E402
import rank_ablation as ra  # noqa: E402

VERSION = 1
DESIGN = "1937"
TOOL = "list_overlap_ablation"
_ISSUE = "https://github.com/YiCheng0608/stock-lab/issues/"
PROPOSAL = _ISSUE + "1937#issuecomment-8118143087"
DECISION = _ISSUE + "1937#issuecomment-8118251497"
LABEL = mb.LABEL
HOLDS, SEGMENTS, TOP = mb.HOLDS, mb.SEGMENTS, mb.TOP
POOL, MAIN = "short_pool", 5
CUTS = ("repeat", "dual")
FAMILY = len(CUTS)
SIDES = ("out", "in")
TOLERANCE = 1e-12  # of a return (1e-10 percentage points)

# One list date: the day, the short pool and the candidate pool in rank order.
Row = Sequence[Any]
Traits = Mapping[str, "frozenset[int] | None"]


class OverlapError(Exception):
    """The run does not hold what the definitions promise."""


# --- the traits and the cuts -----------------------------------------------------------


def traits_of(rows: Sequence[Row]) -> list[dict[str, frozenset[int] | None]]:
    """Per list date the names that carry each trait; None is unknown."""

    out: list[dict[str, frozenset[int] | None]] = []
    before: frozenset[int] | None = None
    for day, short, candidate in rows:
        if len(set(short)) != len(short) or len(set(candidate)) != len(candidate):
            raise OverlapError(f"{day}: a name twice in a pool")
        out.append({"repeat": before, "dual": frozenset(candidate[:TOP])})
        before = frozenset(short[:TOP])
    return out


def without(names: Sequence[int], carried: frozenset[int] | None) -> list[int]:
    """The pool in its order without the names of a trait; unknown takes out
    nothing."""

    return [name for name in names if not carried or name not in carried]


def label(name: int, traits: Traits) -> tuple[bool | None, bool]:
    repeat, dual = traits["repeat"], traits["dual"]
    return None if repeat is None else name in repeat, name in (dual or ())


# --- the inventory (names only) -----------------------------------------------------------


def renewed(lists: Sequence[Sequence[int]]) -> float | None:
    """Of the places from the second list date on, those whose name was on the
    same list the list date before."""

    later = sum(len(names) for names in lists[1:])
    kept = sum(len(set(a) & set(b)) for a, b in zip(lists, lists[1:]))
    return kept / later if later else None


def inventory(rows: Sequence[Row]) -> dict[str, Any]:
    traits = traits_of(rows)
    pools = [list(short) for _, short, _ in rows]
    tops = [names[:TOP] for names in pools]
    places = sum(map(len, tops))
    labels = Counter(
        label(name, found) for top, found in zip(tops, traits) for name in top
    )
    out: dict[str, Any] = {
        "list_dates": len(rows),
        "first_list_date": rows[0][0],
        "last_list_date": rows[-1][0],
        "smallest_pool": min(map(len, pools)),
        "places": places,
        "unknown_places": sum(n for (r, _), n in labels.items() if r is None),
        "repeat_and_dual": labels[True, True],
        "repeat_only": labels[True, False],
        "dual_only": labels[False, True],
        "neither": labels[False, False],
        "renewed": renewed(tops),
        "cuts": {},
    }
    for cut in CUTS:
        known = [
            (names, top, found[cut])
            for names, top, found in zip(pools, tops, traits)
            if found[cut] is not None
        ]
        left = [without(names, found[cut]) for names, found in zip(pools, traits)]
        taken = [sum(n in carried for n in top) for _, top, carried in known]
        depths, late = [], 0
        for names, top, carried in known:
            mine = without(names, carried)[:TOP]
            depths += [names.index(n) + 1 for n in mine if n not in top]
            # Had only the top 5's carriers gone, these would have moved up.
            kept = [n for n in names if n not in top or n not in carried][:TOP]
            late += sum(n in carried for n in kept)
        out["cuts"][cut] = {
            "in_top": sum(taken),
            "known_places": sum(len(top) for _, top, _ in known),
            "in_pool": sum(len(carried & set(names)) for names, _, carried in known),
            "known_pool": sum(len(names) for names, _, _ in known),
            "dates_by_taken": [taken.count(k) for k in range(TOP + 1)],
            "overlap": statistics.fmean(
                len(set(top) & set(mine[:TOP])) / len(top)
                for top, mine in zip(tops, left)
            ),
            "dates_under_top": sum(len(mine) < TOP for mine in left),
            "median_rank_moved_up": statistics.median(depths) if depths else None,
            "deepest_rank_moved_up": max(depths, default=None),
            "carriers_below_the_top": late,
            "renewed": renewed([mine[:TOP] for mine in left]),
        }
    return out


# --- a portfolio ------------------------------------------------------------------------------


def curve(
    picks: Mapping[int, list[int]],
    quote: Callable,
    first: int,
    last: int,
    hold: int,
    top: int | None,
) -> tuple[list[float], dict[str, Any]]:
    """The daily net returns of the K accounts and what they bought; a buy
    without cash is not one (#1934)."""

    done = pr.with_cash(pr.simulate(picks, quote, first, last, hold, top), quote, last)
    returns = pr.daily_returns(done.equity)
    closed = [pr.paid_return(p) for p in done.positions]
    return returns, {
        "daily_mean": statistics.fmean(returns),
        "return": ec.compounded(returns),
        "max_drawdown": pr.max_drawdown(list(returns)),
        "invested": statistics.fmean(done.invested),
        "trades": bb.trade_block([v for v in closed if v is not None]),
        **{
            key: done.counts[key]
            for key in ("bought", "limit_up", "not_tradable", "unsold", "no_cash")
        },
    }


def stored_series(path: Path) -> dict[str, list[Any]]:
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    return {
        "date": [row["date"] for row in rows],
        **{k: [float(row[k]) for row in rows] for k in ("list_net", "pool_net")},
    }


def cell_of(
    panel: lib.Panel,
    rows: Sequence[Row],
    ended: Mapping[int, tuple[int, float]],
    end: int,
    quote: Callable,
    hold: int,
    expected: Mapping[str, Sequence[Any]],
) -> tuple[dict[str, Any], dict[str, list[float]], list[date]]:
    """One hold: the list as it is and its pool, which must be #1905's
    (``expected``) before a cut is traded, then each cut."""

    position = {day: k for k, day in enumerate(panel.sessions)}
    at = [position[date.fromisoformat(row[0])] for row in rows]
    span = bb.variant_span(at, end, hold)
    if span is None:
        raise OverlapError(f"K={hold}: no list date is sold in the segment")
    kept, first, last = span
    dates = panel.sessions[first : last + 1]
    traits = traits_of(rows)
    gone: Counter = Counter()

    def picks(cut: str | None) -> dict[int, list[int]]:
        names = {
            s + 1: without(row[1], found[cut] if cut else None)
            for s, row, found in zip(at, rows, traits)
            if s in kept_set
        }
        return bb.tradable_picks(names, ended, gone if cut is None else Counter())

    kept_set = set(kept)
    whole = picks(None)
    series, lists = {}, {}
    series["list_net"], lists["list"] = curve(whole, quote, first, last, hold, TOP)
    series["pool_net"], lists["pool"] = curve(whole, quote, first, last, hold, None)
    mine = {"date": [day.isoformat() for day in dates], **series}
    for name, values in mine.items():
        if values != expected[name]:
            raise OverlapError(f"K={hold}: {name} is not #1905's")
    bound = mg.MEANINGFUL / hold
    cuts = {}
    for cut in CUTS:
        chosen = picks(cut)
        net, lists[cut] = curve(chosen, quote, first, last, hold, TOP)
        lists[cut]["dates_under_top"] = sum(len(n) < TOP for n in chosen.values())
        series[f"{cut}_net"] = net
        gaps = [a - b for a, b in zip(series["list_net"], net, strict=True)]
        cuts[cut] = {
            "net": ra.intervals(gaps, hold, bound, FAMILY),
            "windows": mb.paired(series["list_net"], net, dates),
        }
    return (
        {
            "hold": hold,
            "first_session": dates[0].isoformat(),
            "last_session": dates[-1].isoformat(),
            "list_dates": len(kept),
            "independent": len(kept) // hold,
            "sessions_without_a_list": kept[-1] - kept[0] + 1 - len(kept),
            "gone_before_buy_in_pool": gone["gone_before_buy"],
            "bound": bound,
            "family": FAMILY,
            "lists": lists,
            "cuts": cuts,
        },
        series,
        dates,
    )


# --- each trait's part of the gap ------------------------------------------------------------


def places_of(
    panel: lib.Panel,
    rows: Sequence[Row],
    ended: Mapping[int, tuple[int, float]],
    end: int,
    quote: Callable,
) -> list[list[Any]]:
    """#1905's same batch: [list date, name, repeat, dual, {hold: net}, {hold:
    the mean net of that date's pool}, the buys of the date] of each buy."""

    position = {day: k for k, day in enumerate(panel.sessions)}
    at = [position[date.fromisoformat(row[0])] for row in rows]
    span = bb.variant_span(at, end, max(HOLDS))
    if span is None:
        raise OverlapError("no list date holds 20 sessions in the segment")
    kept, first, _ = span
    known = {s: (row, found) for s, row, found in zip(at, rows, traits_of(rows))}
    picks = bb.tradable_picks({s + 1: known[s][0][1] for s in kept}, ended, Counter())
    table: dict[tuple[int, int], dict[int, float]] = {}
    pools: dict[int, dict[int, float]] = {}
    for hold in HOLDS:
        done, everyone = (
            pr.with_cash(pr.simulate(picks, quote, first, end, hold, top), quote, end)
            for top in (TOP, None)
        )
        for p in done.positions:
            key = (p.bought, p.instrument_id)
            table.setdefault(key, {})[hold] = ra.valued(p, Counter())
        by_date: dict[int, list[float]] = {}
        for p in everyone.positions:
            by_date.setdefault(p.bought, []).append(ra.valued(p, Counter()))
        for s, values in by_date.items():
            pools.setdefault(s, {})[hold] = statistics.fmean(values)
    if any(len(found) != len(HOLDS) for found in table.values()):
        raise OverlapError("the three holds do not share every buy")
    buys = Counter(s for s, _ in table)
    return [
        [
            known[s - 1][0][0],
            name,
            *label(name, known[s - 1][1]),
            net,
            pools[s],
            buys[s],
        ]
        for (s, name), net in table.items()
    ]


def same_batch(places: Sequence[Sequence[Any]], rows: Sequence[Sequence[str]]) -> None:
    """The buys and their returns are ``evidence/1905``'s, to the last bit."""

    mine = [[p[0], str(p[1]), *(str(p[4][k]) for k in HOLDS)] for p in places]
    if mine != [list(row) for row in rows]:
        raise OverlapError("the same batch is not #1905's")


GROUPS: dict[str, Callable[[bool | None, bool], bool]] = {
    "repeat": lambda repeat, dual: repeat is True,
    "not_repeat": lambda repeat, dual: repeat is False,
    "unknown": lambda repeat, dual: repeat is None,
    "dual": lambda repeat, dual: dual,
    "not_dual": lambda repeat, dual: not dual,
    "repeat_only": lambda repeat, dual: repeat is True and not dual,
    "dual_only": lambda repeat, dual: repeat is False and dual,
    "both": lambda repeat, dual: repeat is True and dual,
    "neither": lambda repeat, dual: repeat is False and not dual,
}
# Each adds up to the whole gap.
SPLITS = (
    ("repeat", "not_repeat", "unknown"),
    ("dual", "not_dual"),
    ("repeat_only", "dual_only", "both", "neither", "unknown"),
)


def parts_of(
    places: Sequence[Sequence[Any]], hold: int, published: float
) -> dict[str, Any]:
    """The gap of one hold and each group's part of it.  ``published`` is
    #1905's 對同池（每筆）."""

    days: dict[str, list[Sequence[Any]]] = {}
    for place in places:
        days.setdefault(place[0], []).append(place)
    gaps = [
        statistics.fmean(p[4][hold] for p in found) - found[0][5][hold]
        for _, found in sorted(days.items())
    ]
    gap = statistics.fmean(gaps)
    if gap != published:
        raise OverlapError(f"K={hold}: the gap is not #1905's: {gap!r} {published!r}")
    groups = {}
    for name, belongs in GROUPS.items():
        daily = [
            math.fsum(
                (p[4][hold] - p[5][hold]) / p[6] for p in found if belongs(p[2], p[3])
            )
            for _, found in sorted(days.items())
        ]
        mine = [p for p in places if belongs(p[2], p[3])]
        groups[name] = {
            "part": statistics.fmean(daily),
            "interval": ra.intervals(daily, max(HOLDS), mg.MEANINGFUL, 1),
            "buys": len(mine),
            "excess": statistics.fmean(p[4][hold] - p[5][hold] for p in mine)
            if mine
            else None,
            "trades": bb.trade_block([p[4][hold] for p in mine]),
        }
    for split in SPLITS:
        whole = math.fsum(groups[name]["part"] for name in split)
        if abs(whole - gap) > TOLERANCE:
            raise OverlapError(f"K={hold}: {split} add up to {whole!r}, not {gap!r}")
    return {"gap": gap, "list_dates": len(gaps), "groups": groups}


# --- what a cut trades for what ----------------------------------------------------------------


def swaps_of(
    panel: lib.Panel,
    rows: Sequence[Row],
    ended: Mapping[int, tuple[int, float]],
    end: int,
    quote: Callable,
) -> list[list[Any]]:
    """The same batch, each cut's two sides: [cut, side, list date, name, why
    it was not bought ("" if it was), {hold: net}].  ``out``: in the top 5 as
    it is and not in the cut's; ``in``: the other way round.  Each side is
    read from its own list's trades."""

    position = {day: k for k, day in enumerate(panel.sessions)}
    at = [position[date.fromisoformat(row[0])] for row in rows]
    span = bb.variant_span(at, end, max(HOLDS))
    if span is None:
        raise OverlapError("no list date holds 20 sessions in the segment")
    kept, first, _ = span
    known = {s: (row, found) for s, row, found in zip(at, rows, traits_of(rows))}

    def traded(cut: str | None):
        names = {
            s + 1: without(known[s][0][1], known[s][1][cut] if cut else None)
            for s in kept
        }
        picks = bb.tradable_picks(names, ended, Counter())
        nets: dict[tuple[int, int], dict[int, float]] = {}
        for hold in HOLDS:
            done = pr.with_cash(
                pr.simulate(picks, quote, first, end, hold, TOP), quote, end
            )
            for p in done.positions:
                key = (p.bought, p.instrument_id)
                nets.setdefault(key, {})[hold] = ra.valued(p, Counter())
        return {s: found[:TOP] for s, found in picks.items()}, nets

    def missed(name: int, s: int) -> str:
        q = quote(name, s)
        if q is None or not q.tradable:
            return "not_tradable"
        return "limit_up" if q.locked_up else "no_cash"

    whole = traded(None)
    out = []
    for cut in CUTS:
        other = traded(cut)
        for side, (mine, nets), theirs in (
            ("out", whole, other[0]),
            ("in", other, whole[0]),
        ):
            for s, names in mine.items():
                for name in names:
                    if name in theirs[s]:
                        continue
                    net = nets.get((s, name), {})
                    why = "" if net else missed(name, s)
                    if net and len(net) != len(HOLDS):
                        raise OverlapError("the three holds do not share every buy")
                    out.append([cut, side, known[s - 1][0][0], name, why, net])
    return out


def swap_block(swaps: Sequence[Sequence[Any]], hold: int) -> dict[str, Any]:
    """Counts and means only: no interval and no conclusion."""

    out: dict[str, Any] = {}
    for cut in CUTS:
        out[cut] = {}
        for side in SIDES:
            mine = [x for x in swaps if (x[0], x[1]) == (cut, side)]
            nets = [x[5][hold] for x in mine if not x[4]]
            why = Counter(x[4] for x in mine if x[4])
            out[cut][side] = {
                "listed": len(mine),
                "bought": len(nets),
                "winners": sum(v > 0 for v in nets),
                "net": statistics.fmean(nets) if nets else None,
                **{k: why[k] for k in ("limit_up", "not_tradable", "no_cash")},
            }
    return out


# --- the definitions ----------------------------------------------------------------------------


def verdicts(cells: Mapping[tuple[str, int], Mapping[str, Any]]) -> dict[str, Any]:
    explore, used = (cells[s, MAIN]["cuts"] for s in ("explore", "used"))
    out = {}
    for cut in CUTS:
        one, other = explore[cut]["net"], used[cut]["net"]
        out[cut] = {
            "result": ra.conclude(one, other, mg.MEANINGFUL / MAIN),
            "days": one["main"]["days"],
            "days_needed": one["main"].get("joint_days_needed"),
        }
    return out


def definitions() -> dict[str, Any]:
    own = [
        traits_of, without, label, renewed, inventory, curve, cell_of, places_of,
        same_batch, parts_of, swaps_of, swap_block, verdicts,
    ]  # fmt: skip
    imported = [
        ra.interval, ra.intervals, ra.large, ra.small, ra.conclude, ra.valued,
        mg.interval, mg.block_length, mg.block_error, mg.circular_sums, mb.paired,
        bb.tradable_picks, bb.exit_quote, bb.last_bars, bb.variant_span,
        bb.trade_block, pr.simulate, pr.with_cash, pr.no_cash, pr.paid_return,
        pr.buy_units, pr.sale_proceeds, pr.daily_returns, pr.max_drawdown,
    ]  # fmt: skip
    return {
        "version": VERSION,
        "design": DESIGN,
        "label": LABEL,
        "segments": list(SEGMENTS),
        "pool": POOL,
        "main": MAIN,
        "holds": list(HOLDS),
        "top": TOP,
        "cuts": list(CUTS),
        "sides": list(SIDES),
        "splits": [list(split) for split in SPLITS],
        "groups": hashlib.sha256(
            "".join(inspect.getsource(f) for f in GROUPS.values()).encode("utf-8")
        ).hexdigest(),
        "meaningful": mg.MEANINGFUL,
        "alpha": mg.ALPHA,
        "power": mg.POWER,
        "wide_block": mg.WIDE_BLOCK,
        "tolerance": TOLERANCE,
        "no_cash_cost": pr.NO_CASH_COST,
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


# --- the run ----------------------------------------------------------------------------------------


def count_names(lists: Path, out: Path) -> dict[str, list[Row]]:
    """The stored lists of each segment, checked, and their inventory written."""

    checked = mb.verify_lists(lists)
    rows = {s: ec.read_json(lists / mb.LISTS / f"{s}.json")["days"] for s in SEGMENTS}
    found = {s: inventory(rows[s]) for s in SEGMENTS}
    out.mkdir(parents=True, exist_ok=True)
    ec.write_json(
        out / "inventory.json", {"lists_1842_sha256": checked, "segments": found}
    )
    text = "\n".join(inventory_lines(found))
    (out / "inventory.md").write_text(text + "\n", encoding="utf-8")
    return rows


def stored_names() -> list[str]:
    return [
        *(f"run1/daily/{s}-{POOL}-K{k}.csv" for s in SEGMENTS for k in HOLDS),
        *(f"run1/batch/{s}.{kind}" for s in SEGMENTS for kind in ("csv", "json")),
    ]


def run(
    db: Path,
    out: Path,
    lists: Path,
    evidence: Path,
    first_t: date = bb.FIRST_T,
    progress: Callable[[str], None] = lambda text: None,
) -> dict[str, Any]:
    """``evidence`` is the folder of #1905."""

    timings, started = {}, time.monotonic()

    def lap(name: str) -> None:
        timings[name] = time.monotonic() - started - sum(timings.values())
        progress(f"{name}: {timings[name]:.0f} s")

    source = {
        "lists_1842_sha256": mb.verify_lists(lists),
        "evidence_1905_sha256": mg.verify_1875(evidence, stored_names()),
        "first_t": first_t.isoformat(),
        "definitions_sha256": definitions_sha256(),
        "tool_commit": lib._load("explore_research").tool_commit(),
    }
    rows = count_names(lists, out)  # before any price
    progress((out / "inventory.md").read_text(encoding="utf-8"))
    copy = pr.copy_facts(db)
    source.update(latest=copy["latest"], alembic=copy["alembic"])
    market, statuses = ec.load_market(db, out, first_t)
    panel = market.panel
    ended = bb.last_bars(panel, statuses)
    quote = mg.remembered(bb.exit_quote(market, ended))
    lap("load_market")
    ends = {
        s: bb.segment_end(panel.sessions, next(x for x in bb.SEGMENTS if x.key == s))
        for s in SEGMENTS
    }
    cells, parts = {}, {}
    for segment in SEGMENTS:
        mb.days_of(rows[segment], segment)  # refuses a date of another segment
        for hold in HOLDS:
            name = f"{segment}-K{hold}"
            stored = f"run1/daily/{segment}-{POOL}-K{hold}.csv"
            cell, series, dates = cell_of(
                panel, rows[segment], ended, ends[segment], quote, hold,
                stored_series(evidence / stored),
            )  # fmt: skip
            cells[segment, hold] = {"segment": segment, **cell}
            ec.write_json(
                out / "cells" / f"{name}.json",
                {"source": source, **cells[segment, hold]},
            )
            mg.write_rows(
                out / "daily" / f"{name}.csv",
                ["date", *series],
                [[d.isoformat(), *v] for d, *v in zip(dates, *series.values())],
            )
        lap(f"cells-{segment}")
        places = places_of(panel, rows[segment], ended, ends[segment], quote)
        folder = evidence / "run1/batch"
        with (folder / f"{segment}.csv").open(encoding="utf-8", newline="") as handle:
            same_batch(places, list(csv.reader(handle))[1:])
        batch = ec.read_json(folder / f"{segment}.json")["holds"]
        parts[segment] = {
            str(hold): parts_of(
                places, hold, batch[str(hold)]["less_pool"]["main"]["mean"]
            )
            for hold in HOLDS
        }
        swaps = swaps_of(panel, rows[segment], ended, ends[segment], quote)
        for hold in HOLDS:
            parts[segment][str(hold)]["swaps"] = swap_block(swaps, hold)
        mg.write_rows(
            out / "swaps" / f"{segment}.csv",
            ["cut", "side", "list_date", "instrument_id", "not_bought"]
            + [f"net_{k}" for k in HOLDS],
            [[*x[:5], *(x[5].get(k, "") for k in HOLDS)] for x in swaps],
        )
        ec.write_json(
            out / "parts" / f"{segment}.json",
            {"source": source, "segment": segment, "holds": parts[segment]},
        )
        mg.write_rows(
            out / "parts" / f"{segment}.csv",
            ["list_date", "instrument_id", "repeat", "dual",
             *(f"net_{k}" for k in HOLDS), *(f"pool_{k}" for k in HOLDS), "buys"],
            [
                [day, name, "" if repeat is None else int(repeat), int(dual),
                 *(net[k] for k in HOLDS), *(pool[k] for k in HOLDS), buys]
                for day, name, repeat, dual, net, pool, buys in places
            ],
        )  # fmt: skip
        lap(f"parts-{segment}")
    if set(SEGMENTS) == {"explore", "used"}:
        write_report(out, cells, parts, source)
    peak = lib._load("backtest_research").peak_memory_gb()
    ec.write_json(
        out / "timings.json",
        {
            **{key: round(value, 1) for key, value in timings.items()},
            "elapsed": round(time.monotonic() - started, 1),
            "peak_memory_gb": None if peak is None else round(peak, 2),
        },
    )
    return {"cells": cells, "parts": parts}


# --- the report ---------------------------------------------------------------------------------------

CUT_NAMES = {"repeat": "續榜", "dual": "雙榜"}
LIST_NAMES = {
    "list": "現行前 5 名",
    "repeat": "拿掉續榜",
    "dual": "拿掉雙榜",
    "pool": "同池等權",
}
SIDE_NAMES = {"out": "被拿掉的", "in": "遞補進來的"}
GROUP_NAMES = {
    "repeat": "續榜",
    "not_repeat": "不是續榜",
    "unknown": "不知道（每段第一個名單日）",
    "dual": "雙榜",
    "not_dual": "不是雙榜",
    "repeat_only": "只續榜",
    "dual_only": "只雙榜",
    "both": "續榜又雙榜",
    "neither": "都不是",
}
NOTES = (
    "差＝現行 − 拿掉後：正數是有這一群比較好，負數是有這一群比較差。",
    "兩刀的差不能相加：有些股票同時是續榜與雙榜，拿掉後遞補的也不是同一批。",
    "貢獻是現行這 5 個位置的帳，不看拿掉後換誰進來；和拿掉的差是兩件事。",
    "「分不出來」是樣本不夠，不等於沒有作用。",
)


def inventory_lines(found: Mapping[str, Mapping[str, Any]]) -> list[str]:
    pct = ec._pct

    def share(part: int, whole: int) -> str:
        return f"{part:,}／{whole:,}（{pct(part / whole, 1) if whole else '—'}）"

    groups, cuts = [], []
    for segment, b in found.items():
        head = hp.SEGMENTS[segment]
        groups.append(
            [head, f"{b['list_dates']}（{b['first_list_date']}～{b['last_list_date']}）",
             b["places"], *(b[k] for k in ("repeat_only", "dual_only", "repeat_and_dual",
                                          "neither", "unknown_places"))]
        )  # fmt: skip
        for cut, c in b["cuts"].items():
            cuts.append(
                [head, CUT_NAMES[cut], share(c["in_top"], c["known_places"]),
                 share(c["in_pool"], c["known_pool"]), pct(c["overlap"], 1),
                 "／".join(map(str, c["dates_by_taken"])), c["dates_under_top"],
                 f"{c['median_rank_moved_up'] or 0:g}／{c['deepest_rank_moved_up'] or 0}",
                 c["carriers_below_the_top"],
                 f"{pct(b['renewed'], 1)} → {pct(c['renewed'], 1)}"]
            )  # fmt: skip
    return [
        *hp.table(
            ["段", "名單日", "前 5 名檔數", "只續榜", "只雙榜", "兩者都是", "都不是",
             "不知道"],
            groups,
        ),
        "",
        *hp.table(
            ["段", "拿掉", "占前 5 名", "占整個池", "拿掉後和現行的重疊",
             "一天拿掉 0／1／2／3／4／5 檔的天數", "遞補不足 5 檔的天數",
             "遞補的原名次（中位數／最深）", "只拿掉前 5 名裡的話，會遞補進來的同一群",
             "名單自己的續留比例：現行 → 拿掉後"],
            cuts,
        ),
    ]  # fmt: skip


def _daily(value: float | None) -> str:
    return mg._daily(value)


def _head(cell: Mapping[str, Any]) -> list[str]:
    hold = cell["hold"]
    return [hp.SEGMENTS[cell["segment"]], f"{hold}{'（主看）' if hold == MAIN else ''}"]


def cut_table(cells: Sequence[Mapping[str, Any]]) -> list[str]:
    rows = []
    for cell in cells:
        for cut, block in cell["cuts"].items():
            main, wide = block["net"]["main"], block["net"]["wide"]
            rows.append(
                [*_head(cell), CUT_NAMES[cut], main["days"], _daily(main["mean"]),
                 ra._range(main), ra._range(main, "joint_"), ra._range(wide, "joint_"),
                 ra._plain(main.get("joint_detectable")), ra._plain(cell["bound"]),
                 main.get("joint_days_needed", "—")]
            )  # fmt: skip
    return hp.table(
        ["段", "K", "拿掉", "天數", "現行 − 拿掉後，每日平均", "95% 區間",
         "校正後區間", "校正後區間（60 日區塊）", "最小可偵測差距（校正後）", "界線",
         "要多少交易日"],
        rows,
    )  # fmt: skip


def list_table(cells: Sequence[Mapping[str, Any]]) -> list[str]:
    pct, rows = ec._pct, []
    for cell in cells:
        for key, name in LIST_NAMES.items():
            b = cell["lists"][key]
            t = b["trades"]
            due = sum(b[k] for k in ("bought", "limit_up", "not_tradable", "no_cash"))
            rows.append(
                [*_head(cell), name, _daily(b["daily_mean"]), pct(b["return"]),
                 pct(b["max_drawdown"]), t["trades"], pct(t.get("expectancy")),
                 pct(t.get("win_rate"), 1), pct(t.get("tail_p05")), b["bought"],
                 pct(b["bought"] / due if due else None, 1),
                 f"{b['limit_up']}／{b['not_tradable']}", b["unsold"], b["no_cash"],
                 pct(b["invested"], 1), cell["independent"]]
            )  # fmt: skip
    return hp.table(
        ["段", "K", "名單", "每日平均（百分點）", "整段報酬", "最大回撤", "賣出筆數",
         "每筆淨報酬", "勝率", "尾損 p05", "買進", "成交率", "沒買到：鎖漲停／不能買",
         "段末未賣", "沒有現金", "平均投入", "獨立樣本"],
        rows,
    )  # fmt: skip


def part_table(parts: Mapping[str, Mapping[str, Any]]) -> list[str]:
    points, pct, rows = ec._points, ec._pct, []
    for segment in SEGMENTS:
        for hold, block in parts[segment].items():
            head = [hp.SEGMENTS[segment], hold]
            rows.append(
                [*head, "**對同池（每筆）**", "", f"{100 * block['gap']:+.4f}",
                 *[""] * 5]
            )  # fmt: skip
            for name, g in block["groups"].items():
                t = g["trades"]
                rows.append(
                    [*head, GROUP_NAMES[name], g["buys"], f"{100 * g['part']:+.4f}",
                     mg._range(g["interval"]["main"], points, ("low", "high")),
                     points(g["excess"]), pct(t.get("expectancy")),
                     pct(t.get("win_rate"), 1), pct(t.get("tail_p05"))]
                )  # fmt: skip
    return hp.table(
        ["段", "K", "哪一群", "買進筆數", "貢獻（百分點）", "貢獻的 95% 區間（未校正）",
         "這一群每筆對同池（百分點）", "每筆淨報酬", "勝率", "尾損 p05"],
        rows,
    )  # fmt: skip


def swap_table(parts: Mapping[str, Mapping[str, Any]]) -> list[str]:
    rows = []
    for segment in SEGMENTS:
        for hold, block in parts[segment].items():
            for cut in CUTS:
                for side in SIDES:
                    b = block["swaps"][cut][side]
                    rows.append(
                        [hp.SEGMENTS[segment], hold, CUT_NAMES[cut], SIDE_NAMES[side],
                         b["bought"], b["winners"], ec._pct(b["net"]),
                         b["listed"] - b["bought"],
                         f"{b['limit_up']}／{b['not_tradable']}／{b['no_cash']}"]
                    )  # fmt: skip
    return hp.table(
        ["段", "K", "拿掉", "哪一邊", "買進筆數", "賺錢的筆數", "平均每筆淨報酬",
         "沒買到的筆數", "鎖漲停／不能買／沒有現金"],
        rows,
    )  # fmt: skip


def window_table(cells: Sequence[Mapping[str, Any]]) -> list[str]:
    rows = [
        [hp.SEGMENTS[cell["segment"]], CUT_NAMES[cut], width, w["windows"],
         ec._points(w.get("median")), ec._points(w.get("worst")), w.get("wins", "—"),
         "樣本不足" if w["thin"] else ""]
        for cell in cells
        if cell["hold"] == MAIN
        for cut, block in cell["cuts"].items()
        for width, w in block["windows"].items()
    ]  # fmt: skip
    return hp.table(
        ["段", "拿掉", "窗", "不重疊的窗", "中位數", "最差", "現行贏幾窗", "註"], rows
    )


def write_report(out: Path, cells, parts, source) -> None:
    ordered = [cells[s, k] for s in SEGMENTS for k in HOLDS]
    found = verdicts(cells)
    ec.write_json(out / "verdict.json", {"source": source, "cuts": found})
    sections = {
        f"結論（條件事先寫死，只看 K＝{MAIN}）": hp.table(
            ["拿掉", "結論", "探索段天數", "要多少交易日"],
            [
                [CUT_NAMES[c], ra.RESULTS[v["result"]], v["days"], v["days_needed"] or "—"]
                for c, v in found.items()
            ],
        ),
        "不看報酬的盤點": (out / "inventory.md").read_text("utf-8").splitlines(),
        "拿掉一群：實際成交、扣成本，每日（百分點）": cut_table(ordered),
        "四份名單並列": list_table(ordered),
        "各群對「對同池（每筆）」的貢獻（同一批，只描述）": part_table(parts),
        "換掉了什麼（同一批，只列）": swap_table(parts),
        f"60／120 日窗的複利報酬差（K＝{MAIN}，百分點，只描述）": window_table(ordered),
    }  # fmt: skip
    lines = [
        f"# 短線前 5 名的續榜與雙榜（{TOOL} 第 {VERSION} 版，#{DESIGN}）",
        "",
        f"**{LABEL}。**",
        "",
        f"- 定義：[草案]({PROPOSAL})、[決定]({DECISION})",
        f"- `tool_commit` `{source['tool_commit']}`；`definitions_sha256` "
        f"`{source['definitions_sha256']}`",
        f"- 研究 DB：最新交易日 {source['latest']}，alembic `{source['alembic']}`；"
        "只輸出探索段與已用段的短線池",
        f"- 校正後區間：{FAMILY} 個結論一起 95%（Bonferroni）",
        "- 對帳：現行與同池的每日報酬、同一批的每一筆、對同池（每筆）都和 #1905 "
        "逐位相同；各群貢獻加總等於總差",
        *(f"- {note}" for note in NOTES),
        "",
    ]
    for title, body in sections.items():
        lines += [f"## {title}", "", *body, ""]
    (out / "summary.md").write_text("\n".join(lines), encoding="utf-8")


# --- the command line -------------------------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"{TOOL}.py", description=__doc__)
    parser.add_argument("--db", help="the research DB (read only)")
    parser.add_argument("--out", required=True, help="a new directory")
    parser.add_argument("--lists", required=True, help="evidence/1842 (read only)")
    parser.add_argument("--evidence", help="evidence/1905 (read only)")
    parser.add_argument(
        "--inventory", action="store_true", help="count the names only: no database"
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
    parser = _parser()
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    if not args.inventory and not (args.db and args.evidence):
        parser.error("--db and --evidence are needed without --inventory")
    out, lists = Path(args.out), Path(args.lists)
    if not args.inventory:
        problems = lib._load("exit_research").refusals(Path(args.db), args.min_free_gb)
        if problems:
            print(json.dumps({"refused": problems}))
            return 2
    try:
        for folder in (lists, *([Path(args.evidence)] if args.evidence else [])):
            if out.resolve().is_relative_to(folder.resolve()):
                raise OverlapError("--out is inside an evidence directory (read only)")
        if out.exists() and any(out.iterdir()):
            raise OverlapError("--out is not empty; use a new one")
        if args.inventory:
            count_names(lists, out)
        else:
            with mb.reading(Path(args.db)):
                run(
                    Path(args.db), out, lists, Path(args.evidence), args.first,
                    progress=lambda text: print(text, file=sys.stderr, flush=True),
                )  # fmt: skip
    except (OverlapError, ra.AblationError, mg.GapError, mb.MomentumError) as error:
        print(json.dumps({"stopped": str(error)}, ensure_ascii=False))
        return 3
    print(json.dumps({"out": args.out}))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
