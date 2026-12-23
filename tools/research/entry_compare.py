"""One list, three entries: the next open, a limit at T's close and a limit
one ATR14 below it, sold on the same session (#1842, #1834 stage 1).

只列不判: a description, never a test.  No hypothesis is registered, no t or p
value is computed and the validation segment is never rebuilt.

The definitions are docs/spec/backtest_data.md「只換進場」, fixed before any
return was computed (``PROPOSAL``, ``DECISION``):

- lists: #1604's rebuilt pools, the top 5, K=5 (short) and K=20 (candidate);
- entries: ``open`` (T+1's open, the baseline), ``zone`` (a limit at T's close)
  and ``pullback`` (a limit at T's close − 1×ATR14), T+1..T+3, filled by
  ``trade_research.enter_zone``;
- every entry is sold on the baseline's session (T+K), by
  ``portfolio_research.simulate`` itself: only the quotes it reads differ
  (``plan_quote``).  A name not bought stays cash;
- the difference to the baseline is split into the names bought and the names
  missed: name by name (exact, no order), and on the curves through a contrast
  curve (the missed names bought as the baseline).  That curve needs to know
  on T+1 what fills by T+3: it is bookkeeping, not something tradable.

Two steps, each cell its own file: the lists of each segment
(``lists/<segment>.json``), then ``cells/<segment>-<pool>.json``.  A file
already there is kept (``--force`` redoes the cells asked for), and the report
is written once all four cells exist.  The baseline must equal the same cell
of #1697 (``--evidence``) or nothing else of the cell is computed.  The
outputs carry no clock (``timings.json`` apart), so a rerun is byte-identical.

Read only (``mode=ro`` + ``query_only``) and refused as ``backtest_baseline``.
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
from dataclasses import dataclass, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backtest_baseline as bb  # noqa: E402
import evidence_lib as lib  # noqa: E402
import hold_grid as hg  # noqa: E402
import hold_paired as hp  # noqa: E402
import perf_panel as pp  # noqa: E402
import portfolio_research as pr  # noqa: E402
import trade_research as tr  # noqa: E402

VERSION = 1
DESIGN = "1842"
TOOL = "entry_compare"
_ISSUE = "https://github.com/YiCheng0608/stock-lab/issues/1842#issuecomment-"
PROPOSAL = _ISSUE + "8005846123"
DECISION = _ISSUE + "8005998476"
LABEL = "只列不判，探索段與已用段都看過，不能當成樣本外證據"
CONTRAST = "只用來拆帳，不是可操作的做法"
HOLDS = {"short_pool": 5, "candidate_pool": 20}
SEGMENTS = ("explore", "used")
BASELINE = "open"
LIMITS = {"zone": 0.0, "pullback": 1.0}  # ATR14s below T's close
METHODS = (BASELINE, *LIMITS)
WAIT = 3  # sessions a limit order lives, T+1..T+WAIT (S1's entry_days)
TOP = bb.TOP
TOUCH_SHARE = 0.05  # above it, the expectancy without the exact touches
MISSES = ("not_reached", "limit_up", "not_tradable", "no_limit")


class EntryError(Exception):
    """The run does not hold what the definitions promise."""


# --- the orders ----------------------------------------------------------------------


@dataclass(frozen=True)
class Fill:
    """What became of one name: the session and price of its buy (before
    slippage and fees), or why it was missed."""

    session: int | None
    price: float | None
    reason: str
    touched: bool = False  # the low was exactly the limit
    below: bool = False  # opened below the zone's lower edge


Key = tuple[int, int]  # (T's session index, instrument id)


def limit_price(item: lib.Series, day: date, depth: float) -> float | None:
    """T's close less ``depth`` ATR14, from the bars to T only; None (no
    order) without the close, or without the ATR14 when it is needed."""

    at = item.position.get(day)
    if at is None or not item.close[at] > 0:
        return None
    close = float(item.close[at])
    if not depth:
        return close
    atr = tr.atr14(item, at)
    if atr is None or not close - depth * atr > 0:
        return None
    return close - depth * atr


def limit_fill(ctx: tr.Context, item: lib.Series, s: int, last: int, depth: float):
    """The limit order of signal session ``s``, filled by ``enter_zone``."""

    day = ctx.panel.sessions[s]
    limit = limit_price(item, day, depth)
    if limit is None:
        return Fill(None, None, "no_limit")
    lower = limit_price(item, day, 1.0)
    bars = tr.TradeBars(ctx, item, s, last)
    entry, below = tr.enter_zone(
        bars, limit, -math.inf if lower is None else lower, WAIT
    )
    if entry.session is None or entry.price is None:
        seen = [bars[k] for k in range(min(WAIT, len(bars)))]
        if entry.limit_blocked:
            reason = "limit_up"
        elif all(bar.suspended or bar.locked_up for bar in seen):
            locked = any(bar.locked_up for bar in seen)
            reason = "limit_up" if locked else "not_tradable"
        else:
            reason = "not_reached"
        return Fill(None, None, reason)
    bar = bars[entry.session - 1]
    return Fill(
        s + entry.session,
        entry.price / (1.0 + tr.SLIPPAGE),
        "filled",
        touched=math.isclose(bar.low, limit, rel_tol=1e-9),
        below=below,
    )


def open_fill(quote: Callable, instrument_id: int, s: int) -> Fill:
    """The baseline's buy: T+1's open, under the engine's own two refusals."""

    q = quote(instrument_id, s + 1)
    if q is None or not q.tradable:
        return Fill(None, None, "not_tradable")
    if q.locked_up:
        return Fill(None, None, "limit_up")
    return Fill(s + 1, q.open, "filled")


def plan_quote(quote: Callable, plan: Mapping[Key, Fill]) -> Callable:
    """The quotes ``simulate`` reads for a plan of fills, keyed by (T, id).

    The engine buys on T+1 only.  A name filled later is "bought" there at its
    own fill price and, until the fill, valued at the cash paid for it, so the
    share is cash in all but name; from the fill on it is the real quote.  A
    name never filled is not tradable on T+1: its share stays cash."""

    def quoted(key: Key, s: int):
        fill = plan[key]
        if fill.session is None or fill.price is None:
            return None
        if s < fill.session:
            cash = fill.price * (1.0 + pr.SLIPPAGE) * (1.0 + pr.FEE)
            return pr.Quote(fill.price, cash, True)
        found = quote(key[1], s)
        if s == fill.session:
            if found is None or not found.tradable:
                raise EntryError(f"filled without a tradable quote: {key} {s}")
            return replace(found, open=fill.price, locked_up=False)
        return found

    return quoted


def contrast(plan: Mapping[Key, Fill], base: Mapping[Key, Fill]) -> dict[Key, Fill]:
    """The names the limit missed bought as the baseline (``CONTRAST``)."""

    return {
        key: base[key] if fill.session is None else fill for key, fill in plan.items()
    }


# --- one plan's portfolio -------------------------------------------------------------


@dataclass
class Traded:
    returns: list[float]
    invested: list[float]  # without the shares still waiting for their fill
    positions: list[Any]  # the engine's, with the real id and fill session
    net: dict[Key, float | None]  # each buy's net return; None while unsold


def trade(
    names: Mapping[int, Sequence[int]],
    plan: Mapping[Key, Fill],
    quote: Callable,
    first: int,
    last: int,
    hold: int,
) -> Traded:
    if hold <= WAIT:
        raise EntryError("a fill on the sale's session: the order within it is unknown")
    picks = {s + 1: [(s, name) for name in due] for s, due in names.items()}
    simulated = pr.simulate(picks, plan_quote(quote, plan), first, last, hold, TOP)
    waiting = [0.0] * len(simulated.equity)
    positions, net = [], {}
    for p in simulated.positions:
        key, fill = p.instrument_id, plan[p.instrument_id]
        for s in range(p.bought, fill.session):
            waiting[s - first] += p.cost
        net[key] = bb.trade_return(p)
        positions.append(replace(p, instrument_id=key[1], bought=fill.session))
    invested = [
        share - idle / equity if equity > 0 else 0.0
        for share, idle, equity in zip(simulated.invested, waiting, simulated.equity)
    ]
    return Traded(pr.daily_returns(simulated.equity), invested, positions, net)


# --- the measures ------------------------------------------------------------------------


def first_only(positions: Sequence[Any]) -> dict[str, Any]:
    """``trade_block`` over a name's first buy only, as #1697."""

    flags = hg.first_flags(positions)
    kept = [bb.trade_return(p) for p, dup in zip(positions, flags) if not dup]
    return bb.trade_block([value for value in kept if value is not None])


def _mean(values: Sequence[float]) -> float | None:
    return statistics.fmean(values) if values else None


def _group(values: Sequence[float]) -> dict[str, Any]:
    return {
        "count": len(values),
        "mean": _mean(values),
        "win_rate": sum(v > 0 for v in values) / len(values) if values else None,
    }


def split_by_name(
    plan: Mapping[Key, Fill],
    mine: Mapping[Key, float | None],
    base: Mapping[Key, float | None],
) -> dict[str, Any]:
    """Every due name's return less the baseline's, over all of them: a name
    is bought or missed, so the two columns add up to the difference with no
    order to choose.  Cash returns 0; a name still unsold on the segment's
    last session is counted apart."""

    bought, missed, cost, only_limit = [], [], [], []
    unsold = 0
    for key, fill in plan.items():
        my, other = mine.get(key, 0.0), base.get(key, 0.0)
        if my is None or other is None:
            unsold += 1
            continue
        if fill.session is None:
            missed.append(my - other)
            if key in base:
                cost.append(other)
        else:
            bought.append(my - other)
            if key not in base:
                only_limit.append(my)
    count = len(bought) + len(missed)
    if not count:
        return {"names": 0, "unsold": unsold}
    total = math.fsum((*bought, *missed)) / count
    parts = (math.fsum(bought) / count, math.fsum(missed) / count)
    if not math.isclose(total, sum(parts), abs_tol=1e-12):
        raise EntryError(f"the two columns do not add up: {total} {parts}")
    return {
        "names": count,
        "unsold": unsold,
        "difference": total,
        "bought": parts[0],
        "missed": parts[1],
        "missed_names": len(missed),
        "missed_at_baseline": _group(cost),
        "bought_only_by_limit": _group(only_limit),
    }


def touches(plan: Mapping[Key, Fill], traded: Traded) -> dict[str, Any]:
    """The fills whose low was exactly the limit (a queue may not fill them)."""

    keys = {key for key, fill in plan.items() if fill.touched}
    bought = len(traded.positions)
    share = len(keys) / bought if bought else None
    returns = [traded.net[key] for key in keys if traded.net[key] is not None]
    out = {
        "count": len(keys),
        "share": share,
        "mean": math.fsum(returns) / len(returns) if returns else None,
        "expectancy_without": None,
    }
    if share is not None and share > TOUCH_SHARE:
        held = [
            p for key, p in zip(traded.net, traded.positions, strict=True)
            if key not in keys
        ]  # fmt: skip
        out["expectancy_without"] = first_only(held).get("expectancy")
    return out


def compounded(returns: Sequence[float]) -> float:
    return math.prod(1.0 + value for value in returns) - 1.0


def paired(
    curves: Mapping[str, Sequence[float]], dates: Sequence[date]
) -> dict[str, Any]:
    """The method less the baseline on ``hold_paired``'s windows.  ``curves``:
    ``mine``, ``contrast`` and ``base``.  The medians are of the difference;
    the means, over the main windows, are what the two columns add up to."""

    out = {}
    for width, stride in hp.STRIDES.items():
        windows, total, bought, missed = [], [], [], []
        for end in bb.window_ends(len(dates), width):
            span = slice(end + 1 - width, end + 1)
            mine, middle, base = (
                compounded(curves[name][span]) for name in ("mine", "contrast", "base")
            )
            windows.append((dates[span.start].isoformat(), dates[end].isoformat()))
            # Rounded as hold_paired: an equal pair is 0, not a float residue.
            total.append(round(mine - base, 12))
            bought.append(middle - base)
            missed.append(mine - middle)
            if not math.isclose(total[-1], bought[-1] + missed[-1], abs_tol=1e-9):
                raise EntryError(f"the two columns do not add up in {windows[-1]}")
        if not windows:
            out[str(width)] = {"windows": 0, "thin": True}
            continue
        main = hp.pick_windows(windows, stride, 0)
        out[str(width)] = {
            "windows": len(main),
            "thin": len(main) < hp.MIN_WINDOWS,
            **hp.summarize(total, windows, stride),
            "mean": _mean([total[i] for i in main]),
            "mean_bought": _mean([bought[i] for i in main]),
            "mean_missed": _mean([missed[i] for i in main]),
        }
    return out


def method_block(
    plan: Mapping[Key, Fill], traded: Traded, gone: int, signal: Mapping[Key, int]
) -> dict[str, Any]:
    """One entry over the whole segment."""

    reasons = Counter(f.reason for f in plan.values() if f.session is None)
    waits = Counter(
        f.session - signal[key] for key, f in plan.items() if f.session is not None
    )
    bought, due = len(traded.positions), len(plan) + gone
    held = [p.sold - p.bought + 1 for p in traded.positions if p.sold is not None]
    stats = first_only(traded.positions)
    return {
        "due": due,
        "bought": bought,
        "fill_rate": bought / due if due else None,
        "filled_on": {str(k): waits.get(k, 0) for k in range(1, WAIT + 1)},
        "missed": {
            **{name: reasons.get(name, 0) for name in MISSES},
            "gone_before_buy": gone,
        },
        "below_lower": sum(f.below for f in plan.values()),
        "trades": stats["trades"],
        "win_rate": stats.get("win_rate"),
        "expectancy": stats.get("expectancy"),
        "max_drawdown": pr.max_drawdown(traded.returns),
        "invested": _mean(traded.invested),
        "sessions_held": _mean(held),
    }


# --- the baseline is #1697's ---------------------------------------------------------------


def grid_cell(
    part: Mapping[str, Any],
    days: Sequence[bb.Day],
    pool: str,
    hold: int,
    panel: lib.Panel,
    ended: Mapping[int, tuple[int, float]],
    end: int,
) -> dict[str, Any]:
    """``hold_grid.grid_segment``'s cell (it only runs its whole grid), from
    the same functions."""

    sessions = list(panel.sessions)
    position = {day: k for k, day in enumerate(sessions)}
    pool_returns = part["variants"][f"{pool}:K{hold}:pool"]["_returns"]
    cell: dict[str, Any] = {"cost_per_session_bps": hg.cost_per_session(hold)}
    for key in hg.KEYS:
        data = part["variants"][f"{pool}:K{hold}:{key}"]
        first = position[data["_dates"][0]]
        variant = bb.Variant(
            pool,
            hold,
            key,
            data["_returns"],
            [(p.bought - first, bb.trade_return(p)) for p in data["_positions"]],
        )
        marks = bb.benchmarks_of(variant, pool_returns, data["_taiex"])
        stats, _windows, duplicates = hg.variant_block(
            data, variant, marks, first_only=key == "top5"
        )
        gone = sum(
            hg.due_names(
                bb.selected_ids(getattr(item, bb._attr(pool))),
                position[item.day] + 1,
                ended,
                TOP if key == "top5" else None,
            )[1]
            for item in days
            if position[item.day] + hold <= end
        )
        cell[key] = {
            "source_kind": bb.HISTORICAL_SIM,
            **{
                name: data[name]
                for name in (
                    "first_list_date", "last_list_date", "list_dates",
                    "first_session", "last_session", "regime_days",
                )
            },
            "samples": pp.maturity(
                hg.list_days(days, pool, key), key, sessions, end, hold
            ),
            "fills": hg.fills(data["counts"], gone, data["_positions"], duplicates),
            **stats,
        }  # fmt: skip
    return json.loads(json.dumps(cell, default=str))


def differing(mine: Any, theirs: Any, path: str = "") -> list[str]:
    """The paths at which two JSON values differ (exactly, floats too)."""

    if isinstance(mine, dict) and isinstance(theirs, dict):
        out = []
        for name in sorted({*mine, *theirs}):
            if name not in mine or name not in theirs:
                out.append(f"{path}/{name}: only on one side")
            else:
                out += differing(mine[name], theirs[name], f"{path}/{name}")
        return out
    return [] if mine == theirs else [f"{path}: {mine} != {theirs}"]


# --- one cell ------------------------------------------------------------------------------


def due_plan(
    days: Sequence[bb.Day],
    pool: str,
    hold: int,
    end: int,
    position: Mapping[date, int],
    ended: Mapping[int, tuple[int, float]],
) -> tuple[dict[int, list[int]], int, int]:
    """{T: the names due}, and the curve's first and last session: the
    baseline's (``variant_span``, ``tradable_picks``, the first ``TOP``)."""

    by_position = {position[item.day]: item for item in days}
    span = bb.variant_span(sorted(by_position), end, hold)
    if span is None:
        raise EntryError(f"no list date of {pool} is sold in the segment")
    kept, first, last = span
    picks = bb.tradable_picks(
        {s + 1: bb.selected_ids(getattr(by_position[s], bb._attr(pool))) for s in kept},
        ended,
        Counter(),
    )
    return {s - 1: names[:TOP] for s, names in picks.items()}, first, last


def compare_cell(
    market,
    days: Sequence[bb.Day],
    statuses: Mapping[int, str],
    end: int,
    regimes_at: Mapping[date, str],
    pool: str,
    expected: Mapping[str, Any] | None,
    progress: Callable[[str], None] = lambda text: None,
) -> dict[str, Any]:
    """One pool of one segment.  ``expected`` is #1697's cell; when the
    baseline differs from it no other entry is traded."""

    hold, panel = HOLDS[pool], market.panel
    ended = bb.last_bars(panel, statuses)
    part = bb.baseline(
        market, days, statuses, end, regimes_at, progress, holds={pool: (hold,)}
    )
    grid = grid_cell(part, days, pool, hold, panel, ended, end)
    problems = [] if expected is None else differing(grid, expected)
    out: dict[str, Any] = {
        "pool": pool,
        "hold": hold,
        "baseline_1697": grid,
        "baseline_check": "not_checked"
        if expected is None
        else ("different" if problems else "same"),
        "baseline_differences": problems[:50],
    }
    if problems:
        return out
    position = {day: k for k, day in enumerate(panel.sessions)}
    names, first, last = due_plan(days, pool, hold, end, position, ended)
    quote = bb.exit_quote(market, ended)
    keys = [(s, name) for s in sorted(names) for name in names[s]]
    signal = {key: key[0] for key in keys}
    ctx = tr.Context(market, Path(), panel.sessions[end])
    plans = {BASELINE: {key: open_fill(quote, key[1], key[0]) for key in keys}}
    for method, depth in LIMITS.items():
        plans[method] = {
            key: limit_fill(ctx, panel.series[key[1]], key[0], end, depth)
            for key in keys
        }
    data = part["variants"][f"{pool}:K{hold}:top5"]
    base = trade(names, plans[BASELINE], quote, first, last, hold)
    if base.returns != data["_returns"]:
        raise EntryError("the replaced quotes change the baseline's daily returns")
    gone = grid["top5"]["fills"]["gone_before_buy"]
    out["methods"] = {BASELINE: method_block(plans[BASELINE], base, gone, signal)}
    for name in ("due", "bought", "fill_rate"):
        if out["methods"][BASELINE][name] != grid["top5"]["fills"][name]:
            raise EntryError(f"the baseline's {name} is not the grid's")
    for name in ("trades", "win_rate", "expectancy", "max_drawdown"):
        if out["methods"][BASELINE][name] != grid["top5"]["all"].get(name):
            raise EntryError(f"the baseline's {name} is not the grid's")
    for method in LIMITS:
        plan = plans[method]
        mine = trade(names, plan, quote, first, last, hold)
        middle = trade(names, contrast(plan, plans[BASELINE]), quote, first, last, hold)
        curves = {
            "mine": mine.returns,
            "contrast": middle.returns,
            "base": base.returns,
        }
        out["methods"][method] = {
            **method_block(plan, mine, gone, signal),
            "touched": touches(plan, mine),
            "by_name": split_by_name(plan, mine.net, base.net),
            "paired": paired(curves, data["_dates"]),
        }
        progress(f"{pool} {method}: done")
    return out


# --- the definitions -------------------------------------------------------------------------


def definitions() -> dict[str, Any]:
    """Everything the comparison is defined by (``definitions_sha256``)."""

    own = [
        limit_price, limit_fill, open_fill, plan_quote, contrast, trade, first_only,
        split_by_name, touches, paired, method_block, grid_cell, due_plan, compare_cell,
    ]  # fmt: skip
    imported = [
        tr.enter_zone, tr.atr14, tr.TradeBars, hp.pick_windows, hp.summarize,
    ]  # fmt: skip
    return {
        "version": VERSION,
        "design": DESIGN,
        "proposal": PROPOSAL,
        "decision": DECISION,
        "label": LABEL,
        "holds": HOLDS,
        "segments": list(SEGMENTS),
        "limits": LIMITS,
        "wait": WAIT,
        "top": TOP,
        "touch_share": TOUCH_SHARE,
        "strides": {str(k): v for k, v in hp.STRIDES.items()},
        "min_windows": hp.MIN_WINDOWS,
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


# --- the two steps -----------------------------------------------------------------------------


def write_json(path: Path, value: Any) -> None:
    """Whole or not at all: a file that exists is a finished step."""

    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".partial")
    partial.write_text(
        json.dumps(value, ensure_ascii=False, indent=1, default=str) + "\n",
        encoding="utf-8",
    )
    partial.replace(path)


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _same_source(path: Path, stored: Mapping[str, Any], source: Mapping[str, Any]):
    if stored["source"] != source:
        raise EntryError(
            f"{path}: made from another copy, code or range; use a new --out"
        )


def save_lists(out: Path, days: Sequence[bb.Day], source: Mapping[str, Any]) -> None:
    for segment in SEGMENTS:
        mine = [item for item in days if bb.segment_of(item.day).key == segment]
        write_json(
            out / "lists" / f"{segment}.json",
            {
                "source": source,
                "segment": segment,
                "days": [
                    [
                        item.day.isoformat(),
                        bb.selected_ids(item.short),
                        bb.selected_ids(item.candidate),
                    ]
                    for item in mine
                ],
            },
        )


def load_lists(out: Path, segment: str, source: Mapping[str, Any]) -> list[bb.Day]:
    path = out / "lists" / f"{segment}.json"
    stored = read_json(path)
    _same_source(path, stored, source)

    def picks(ids):
        return [bb.Pick(name, rank, ()) for rank, name in enumerate(ids, start=1)]

    return [
        bb.Day(date.fromisoformat(day), picks(short), picks(candidate), {}, "")
        for day, short, candidate in stored["days"]
    ]


def load_market(db: Path, out: Path, first_t: date):
    """The market and statuses ``rebuild_range`` loads, without the rebuild."""

    market = pr.load_market(
        db, first_t - timedelta(days=bb.LOAD_DAYS), out / "raw", capital_reduction=True
    )
    con = lib.connect_read_only(db)
    try:
        statuses = dict(con.execute("select id, status from instruments"))
    finally:
        con.close()
    return market, statuses


def run(
    db: Path,
    out: Path,
    evidence: Path | None,
    segments: Sequence[str] = SEGMENTS,
    pools: Sequence[str] = tuple(HOLDS),
    force: bool = False,
    first_t: date = bb.FIRST_T,
    progress: Callable[[str], None] = lambda text: None,
) -> list[str]:
    """The missing files, then the report.  The cells whose baseline is not
    #1697's come back (the caller stops on them)."""

    started, timings = time.monotonic(), {}
    out.mkdir(parents=True, exist_ok=True)
    grids = None
    evidence_sha256 = None
    if evidence is not None:
        evidence_sha256 = hp.verify_inputs(evidence)
        grids = read_json(evidence / "run" / "tables.json")["segments"]
    copy = pr.copy_facts(db)
    source = {
        "latest": copy["latest"],
        "alembic": copy["alembic"],
        "first_t": first_t.isoformat(),
        "definitions_sha256": definitions_sha256(),
        "tool_commit": lib._load("explore_research").tool_commit(),
        "evidence_1697_sha256": evidence_sha256,
    }
    market = statuses = None
    if not all((out / "lists" / f"{s}.json").exists() for s in SEGMENTS):
        rebuilt = bb.rebuild_range(db, out, first_t, None, progress)
        market, statuses = rebuilt.market, rebuilt.statuses
        timings.update(rebuilt.timings)
        save_lists(out, rebuilt.days, source)
    regimes_at = None
    for segment in segments:
        for pool in pools:
            path = out / "cells" / f"{segment}-{pool}.json"
            if path.exists() and not force:
                _same_source(path, read_json(path), source)
                progress(f"{path.name}: kept")
                continue
            days = load_lists(out, segment, source)
            if not days:
                continue
            if market is None:
                tick = time.monotonic()
                market, statuses = load_market(db, out, first_t)
                timings["load_market"] = time.monotonic() - tick
            if regimes_at is None:
                regimes_at = bb.regimes_by_day(market.panel)
            tick = time.monotonic()
            end = bb.segment_end(
                market.panel.sessions,
                next(s for s in bb.SEGMENTS if s.key == segment),
            )
            expected = (
                None if grids is None
                else grids[segment]["pools"][pool][str(HOLDS[pool])]
            )  # fmt: skip
            cell = compare_cell(
                market, days, statuses, end, regimes_at, pool, expected, progress
            )
            write_json(path, {"source": source, "segment": segment, **cell})
            timings[path.stem] = time.monotonic() - tick
            if cell["baseline_check"] == "different":
                break
    cells = {
        path.stem: read_json(path)
        for segment in SEGMENTS
        for pool in HOLDS
        if (path := out / "cells" / f"{segment}-{pool}.json").exists()
    }
    different = [k for k, c in cells.items() if c["baseline_check"] == "different"]
    if not different and len(cells) == len(SEGMENTS) * len(HOLDS):
        for name, cell in cells.items():
            _same_source(Path(name), cell, source)
        (out / "summary.md").write_text(
            markdown(list(cells.values()), source), encoding="utf-8"
        )
        write_csv(out / "entries.csv", list(cells.values()))
    peak = lib._load("backtest_research").peak_memory_gb()
    write_json(
        out / "timings.json",
        {
            **{key: round(value, 1) for key, value in timings.items()},
            "elapsed": round(time.monotonic() - started, 1),
            "peak_memory_gb": None if peak is None else round(peak, 2),
        },
    )
    return different


# --- the report ------------------------------------------------------------------------------------

METHOD_NAMES = {
    "open": "隔天開盤（基準）",
    "zone": "限價 T 收盤",
    "pullback": "限價 T 收盤 − 1×ATR14",
}


def _pct(value: float | None, digits: int = 2) -> str:
    return "—" if value is None else f"{value * 100:.{digits}f}%"


def _points(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:+.2f}"


def whole_table(cell: Mapping[str, Any]) -> list[str]:
    rows = []
    for method, m in cell["methods"].items():
        missed = m["missed"]
        rows.append(
            [
                METHOD_NAMES[method], m["due"], m["bought"], _pct(m["fill_rate"], 1),
                "／".join(str(v) for v in m["filled_on"].values()),
                "／".join(str(missed[k]) for k in (*MISSES, "gone_before_buy")),
                m["trades"], _pct(m["win_rate"], 1), _pct(m["expectancy"]),
                _pct(m["max_drawdown"]), _pct(m["invested"], 1),
                f"{m['sessions_held']:.1f}" if m["sessions_held"] else "—",
            ]
        )  # fmt: skip
    return hp.table(
        ["進場", "應買", "買進", "成交率", "第 1／2／3 根成交",
         "沒買到：沒碰到／鎖漲停／不能買／沒掛單／已下市", "筆數（第一筆）", "勝率",
         "淨期望", "最大回撤", "平均投入比例", "平均持有天數"],
        rows,
    )  # fmt: skip


def name_table(cell: Mapping[str, Any]) -> list[str]:
    rows = []
    for method in LIMITS:
        m = cell["methods"][method]
        n, t = m["by_name"], m["touched"]
        missed, extra = n["missed_at_baseline"], n["bought_only_by_limit"]
        rows.append(
            [
                METHOD_NAMES[method], n["names"], _points(n["difference"]),
                _points(n["bought"]), _points(n["missed"]), n["missed_names"],
                _pct(missed["mean"]), _pct(missed["win_rate"], 1),
                f"{extra['count']}（{_pct(extra['mean'])}）",
                f"{t['count']}（{_pct(t['share'], 1)}，{_pct(t['mean'])}）",
                "不到 5%" if (t["share"] or 0) <= TOUCH_SHARE
                else _pct(t["expectancy_without"]),
                m["below_lower"],
            ]
        )  # fmt: skip
    return hp.table(
        ["進場", "計入筆數", "每筆差（百分點）", "買到的那些", "沒買到的那些",
         "沒買到筆數", "沒買到的照基準買：平均", "同左：勝率",
         "基準沒買到、限價買到：筆數（平均）", "剛好碰到：筆數（占成交，平均）",
         "剛好碰到全當沒成交的淨期望", "成交價低於進場區下緣"],
        rows,
    )  # fmt: skip


def paired_table(cell: Mapping[str, Any]) -> list[str]:
    rows = []
    for method in LIMITS:
        for width, w in cell["methods"][method]["paired"].items():
            if not w["windows"]:
                rows.append([METHOD_NAMES[method], width, 0, *["—"] * 9, hp.THIN])
                continue
            rows.append(
                [
                    METHOD_NAMES[method], width, w["windows"], _points(w["median"]),
                    f"{_points(w['worst'])}（{w['worst_start']}～{w['worst_end']}）",
                    f"{w['wins']}/{w['windows']}",
                    _points(w["median_without_first"]),
                    f"{_points(w['median_low'])}～{_points(w['median_high'])}",
                    f"{_pct(w['win_share_low'], 0)}～{_pct(w['win_share_high'], 0)}",
                    _points(w["mean"]), _points(w["mean_bought"]),
                    _points(w["mean_missed"]), hp.THIN if w["thin"] else "",
                ]
            )  # fmt: skip
    return hp.table(
        ["進場", "窗", "窗數", "配對差中位數", "最差窗", "贏的窗",
         "拿掉第一個窗的中位數", "其他起點的中位數", "其他起點贏的比例",
         "配對差平均", f"其中買到的那些（{CONTRAST}）",
         f"其中沒買到的那些（{CONTRAST}）", "標示"],
        rows,
    )  # fmt: skip


def markdown(cells: Sequence[Mapping[str, Any]], source: Mapping[str, Any]) -> str:
    lines = [
        f"# 只換進場（{TOOL} 第 {VERSION} 版，#{DESIGN}）",
        "",
        f"**{LABEL}。**",
        "",
        f"- 定義：[草案]({PROPOSAL})、[決定]({DECISION})",
        f"- `tool_commit` `{source['tool_commit']}`；`definitions_sha256` "
        f"`{source['definitions_sha256']}`",
        f"- 研究 DB：最新交易日 {source['latest']}，alembic `{source['alembic']}`",
        "- 三種進場都在 T＋K 收盤賣；沒買到的那一份留現金，報酬 0。驗證段沒有讀。",
        "",
    ]
    checks = {"same": "和 #1697 的同一格完全相同", "not_checked": "沒有核對 #1697"}
    for cell in cells:
        title = f"{hp.SEGMENTS[cell['segment']]}・{hp.POOLS[cell['pool']]}"
        lines += [
            f"## {title}（K＝{cell['hold']}）",
            "",
            f"基準：{checks[cell['baseline_check']]}。",
            "",
            "整段",
            "",
            *whole_table(cell),
            "",
            "逐筆：每一筆應買減基準（百分點），「買到」加「沒買到」等於每筆差",
            "",
            *name_table(cell),
            "",
            "不重疊的窗：限價減基準（百分點），平均的兩欄相加等於配對差平均",
            "",
            *paired_table(cell),
            "",
        ]
    return "\n".join(lines)


def write_csv(path: Path, cells: Sequence[Mapping[str, Any]]) -> None:
    """One row per segment × pool × entry, the nested numbers flattened."""

    def flat(value: Any, prefix: str = "") -> dict[str, Any]:
        if not isinstance(value, Mapping):
            return {prefix: value}
        out: dict[str, Any] = {}
        for name, item in value.items():
            out.update(flat(item, f"{prefix}.{name}" if prefix else str(name)))
        return out

    rows = [
        {"segment": cell["segment"], "pool": cell["pool"], "hold": cell["hold"],
         "entry": method, **flat(block)}
        for cell in cells
        for method, block in cell["methods"].items()
    ]  # fmt: skip
    fields = list(dict.fromkeys(name for row in rows for name in row))
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


# --- the command line ------------------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"{TOOL}.py", description=__doc__)
    parser.add_argument("--db", required=True, help="the research DB (read only)")
    parser.add_argument("--out", required=True)
    parser.add_argument("--evidence", help="evidence/1697, to check the baseline")
    parser.add_argument("--segment", choices=SEGMENTS, action="append")
    parser.add_argument("--pool", choices=tuple(HOLDS), action="append")
    parser.add_argument("--force", action="store_true", help="redo the cells asked for")
    parser.add_argument(
        "--first",
        type=date.fromisoformat,
        default=bb.FIRST_T,
        help=f"first list date (default {bb.FIRST_T})",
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
    different = run(
        db,
        Path(args.out),
        Path(args.evidence) if args.evidence else None,
        args.segment or SEGMENTS,
        args.pool or tuple(HOLDS),
        args.force,
        args.first,
        progress=lambda text: print(text, file=sys.stderr, flush=True),
    )
    print(json.dumps({"out": args.out, "baseline_differs": different}))
    return 3 if different else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
