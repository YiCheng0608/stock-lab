"""The rebuilt lists bought at T+1's open or close, sold at the K-th close or
at the open after it (#1909, #1314 item 140).

只列不判: a description of two segments already seen, never a test.  Nothing
is registered and there is no option for the validation or reserve segments.

The definitions are docs/spec/backtest_data.md「買賣時點」, fixed before any
new return was computed (``PROPOSAL``, ``DECISION``); ``run`` refuses while
``DECISION`` is empty.

- **Legs**: ``METHODS``.  The baseline's two legs are the engine's
  (``portfolio_research.simulate``) and every trade must equal the engine's.
  A close at the limit up is never a buy; an open that cannot be sold waits
  for the next one that can, as the engine's delayed sale.
- **Paired difference**: a name due on a list date, the method less the
  baseline; a name not bought is cash and returns 0.  The list date's mean
  over its names is the unit, so a day counts once.
- **Less the pool**: the same difference of the whole pool, on the same list
  date and with the same legs, taken off.
- **Intervals**: ``momentum_gap``'s block error on the list dates.

``inventory`` counts what cannot be bought or sold and prints no price and no
return.  ``run`` first checks the baseline against #1697 and #1842.  Every
trade and list date is written, so an interval can be redone without the
database.  ``--out`` must be new; the outputs carry no clock (``timings.json``
apart), so a rerun is byte-identical.  Read only, refused as
``backtest_baseline``.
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
from dataclasses import dataclass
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
import news_direction as nd  # noqa: E402
import portfolio_research as pr  # noqa: E402

VERSION = 1
DESIGN = "1909"
TOOL = "trade_timing"
_ISSUE = "https://github.com/YiCheng0608/stock-lab/issues/1909#issuecomment-"
PROPOSAL = _ISSUE + "8074738889"
DECISION = _ISSUE + "8074761375"
LABEL = ec.LABEL
HOLDS, SEGMENTS, TOP = ec.HOLDS, ec.SEGMENTS, ec.TOP

BASELINE = "base"
# method -> (the buy on T+1, the sale)
METHODS = {
    BASELINE: ("open", "close"),
    "a": ("close", "close"),
    "b": ("open", "next_open"),
    "c": ("close", "next_open"),
}
OTHERS = tuple(name for name in METHODS if name != BASELINE)
JUDGED = ("a", "b")  # c is about their sum: described only
ALPHA = 0.05  # two-sided
TESTS = len(JUDGED) * len(HOLDS)
MEANINGFUL = mg.MEANINGFUL  # a trade
TRIMMED = 0.01  # the list dates with the largest differences, left out
LIMIT_EPS = 1e-9


class TimingError(Exception):
    """The run does not hold what the definitions promise."""


# --- the legs --------------------------------------------------------------------------


@dataclass(frozen=True)
class Leg:
    """One side of a trade before costs; no session: it did not happen."""

    session: int | None
    price: float | None
    how: str


class Prices:
    """The engine's quotes, and whether a close was at its limit."""

    def __init__(self, market, ended: Mapping[int, tuple[int, float]]):
        self.market, self.ended = market, ended
        self.quote = mg.remembered(bb.exit_quote(market, ended))

    def _bar(self, name: int, s: int) -> int | None:
        panel = self.market.panel
        return panel.series[name].position.get(panel.sessions[s])

    def close_at_limit(self, name: int, s: int, side: int) -> bool:
        """``side`` 1: the raw close is the limit up, 0: the limit down."""

        at = self._bar(name, s)
        bounds = None if at is None else self.market.limits(name, at)
        if bounds is None:
            return False
        close = self.market.raw[name][2][at]
        if side:
            return close >= bounds[1] - LIMIT_EPS
        return close <= bounds[0] + LIMIT_EPS

    def rebased(self, name: int, s: int, later: int) -> bool:
        """The adjustment factor changes between two sessions (ex-date)."""

        factors = []
        for at in (self._bar(name, s), self._bar(name, later)):
            raw = None if at is None else self.market.raw[name][2][at]
            if not raw or not raw > 0:
                return False
            factors.append(self.market.panel.series[name].close[at] / raw)
        return not math.isclose(*factors, rel_tol=1e-9)


def buy_leg(prices: Prices, name: int, s: int, when: str) -> Leg:
    """The buy on session ``s`` (T+1)."""

    q = prices.quote(name, s)
    if q is None or not q.tradable:
        return Leg(None, None, "not_tradable")
    if q.locked_up:
        return Leg(None, None, "limit_up")
    if when == "open":
        return Leg(s, q.open, "open")
    if prices.close_at_limit(name, s, 1):
        return Leg(None, None, "limit_up_close")
    return Leg(s, q.close, "close")


def sale_leg(prices: Prices, name: int, due: int, end: int, when: str) -> Leg:
    """The sale: at ``due``'s close, or at the first open after it; a session
    that cannot be sold passes it to the next open, up to ``end``."""

    def sellable(s: int):
        q = prices.quote(name, s)
        return q if q is not None and q.tradable and not q.locked_down else None

    if when == "close" and (q := sellable(due)) is not None:
        return Leg(due, q.close, "close")
    for s in range(due + 1, end + 1):
        if (q := sellable(s)) is not None:
            on_time = when == "next_open" and s == due + 1
            return Leg(s, q.open, "next_open" if on_time else "delayed")
    return Leg(None, None, "unsold")


def net_return(buy: float, sale: float) -> float:
    """The engine's, after the 68.5 bps."""

    return pr.sale_proceeds(pr.buy_units(1.0, buy), sale) - 1.0


@dataclass(frozen=True)
class Trade:
    buy: Leg
    sale: Leg | None  # None: never bought

    @property
    def value(self) -> float | None:
        """What the name's share returned: 0 as cash, None while unsold."""

        if self.sale is None:
            return 0.0
        if self.sale.price is None:
            return None
        return net_return(self.buy.price, self.sale.price)


def trade_of(prices: Prices, name: int, t: int, hold: int, end: int, method: str):
    when_buy, when_sell = METHODS[method]
    buy = buy_leg(prices, name, t + 1, when_buy)
    if buy.price is None:
        return Trade(buy, None)
    return Trade(buy, sale_leg(prices, name, t + hold, end, when_sell))


# --- the names -------------------------------------------------------------------------


def due_names(
    days: Sequence[bb.Day], pool: str, hold: int, end: int, panel: lib.Panel, ended
) -> dict[int, list[int]]:
    """{T: the pool's names in order} of the list dates every method can be
    sold on: the open after the K-th session is still in the segment."""

    position = {day: k for k, day in enumerate(panel.sessions)}
    listed = {
        position[d.day]: bb.selected_ids(getattr(d, bb._attr(pool))) for d in days
    }
    span = bb.variant_span(sorted(listed), end, hold + 1)
    if span is None:
        raise TimingError(f"no list date of {pool} is sold in the segment")
    picks = bb.tradable_picks({s + 1: listed[s] for s in span[0]}, ended, Counter())
    return {s - 1: names for s, names in picks.items()}


# --- the inventory: no price, no return ---------------------------------------------------


def inventory_block(
    prices: Prices, names: Mapping[int, Sequence[int]], hold: int, end: int
) -> dict[str, int]:
    out: Counter = Counter()
    for t, due in names.items():
        for name in due:
            out["due"] += 1
            opened = buy_leg(prices, name, t + 1, "open")
            closed = buy_leg(prices, name, t + 1, "close")
            if opened.session is None:
                out[f"buy_{opened.how}"] += 1
                continue
            out["bought_open"] += 1
            if closed.session is None:
                out["buy_limit_up_close"] += 1
            last = t + hold
            at_close = sale_leg(prices, name, last, end, "close")
            at_open = sale_leg(prices, name, last, end, "next_open")
            out[f"close_sale_{at_close.how}"] += 1
            out[f"open_sale_{at_open.how}"] += 1
            if at_open.how == "delayed":
                q = prices.quote(name, last + 1)
                locked = q is not None and q.locked_down
                out[
                    "next_open_locked_down" if locked else "next_open_not_tradable"
                ] += 1
                out["next_open_waited_sessions"] += at_open.session - last - 1
            if at_close.how == "close":
                out["close_at_limit_down"] += prices.close_at_limit(name, last, 0)
                if at_open.session is not None:
                    out["ex_date_last_night"] += prices.rebased(
                        name, last, at_open.session
                    )
    return dict(sorted(out.items()))


# --- the statistics -------------------------------------------------------------------------


def _mean(values: Sequence[float]) -> float | None:
    return statistics.fmean(values) if values else None


def interval(values: Sequence[float], length: int) -> dict[str, Any]:
    """The mean with its 95 % interval and the one shared by ``TESTS``
    conclusions; ``detectable`` goes with the second."""

    out: dict[str, Any] = {
        "days": len(values),
        "block": length,
        "blocks": len(values) // length,
        "mean": _mean(values),
    }
    error = mg.block_error(values, length) if values else None
    if error is None:
        return {**out, "thin": True}
    df = out["blocks"] - 1
    single = nd.t_quantile(1 - ALPHA / 2, df) * error
    shared = nd.t_quantile(1 - ALPHA / TESTS / 2, df) * error
    detectable = shared + nd.t_quantile(mg.POWER, df) * error
    return {
        **out,
        "error": error,
        "low": out["mean"] - single,
        "high": out["mean"] + single,
        "shared_low": out["mean"] - shared,
        "shared_high": out["mean"] + shared,
        "detectable": detectable,
        "days_needed": math.ceil(len(values) * (detectable / MEANINGFUL) ** 2),
    }


def trimmed_mean(values: Sequence[float]) -> float | None:
    """Without the ``TRIMMED`` list dates furthest from 0, on either side."""

    drop = math.ceil(len(values) * TRIMMED)
    kept = sorted(range(len(values)), key=lambda k: (-abs(values[k]), k))[drop:]
    return _mean([values[k] for k in sorted(kept)])


def series_block(rows: Sequence[tuple[date, float]], hold: int) -> dict[str, Any]:
    values = [value for _, value in rows]
    years = sorted({day.year for day, _ in rows})
    return {
        "main": interval(values, mg.block_length(hold)),
        "wide": interval(values, mg.WIDE_BLOCK),
        "trimmed": trimmed_mean(values),
        "better_days": sum(v > 0 for v in values) / len(values) if values else None,
        "years": {
            str(year): {
                "list_dates": sum(day.year == year for day, _ in rows),
                "mean": _mean([v for day, v in rows if day.year == year]),
            }
            for year in years
        },
    }


def apart(block: Mapping[str, Any]) -> bool:
    """Told apart from 0 by the shared interval with both block lengths."""

    return all(
        "error" in one and (one["shared_low"] > 0 or one["shared_high"] < 0)
        for one in (block["main"], block["wide"])
    )


def large(block: Mapping[str, Any]) -> bool:
    return apart(block) and abs(block["main"]["mean"]) >= MEANINGFUL


def small(block: Mapping[str, Any]) -> bool:
    return all(
        "error" in one
        and -MEANINGFUL < one["shared_low"]
        and one["shared_high"] < MEANINGFUL
        for one in (block["main"], block["wide"])
    )


def steady(explore: Mapping[str, Any], used: Mapping[str, Any]) -> bool:
    """The same sign in the used segment and without the largest days."""

    mean = explore["main"]["mean"]
    return mean * used["main"]["mean"] > 0 and mean * explore["trimmed"] > 0


def direction_told(explore: Mapping[str, Any], used: Mapping[str, Any]) -> bool:
    """Shown beside every conclusion: "small" comes before "direction", so a
    difference both small and told apart from 0 would not say so."""

    return apart(explore) and steady(explore, used)


def conclude(explore: Mapping[str, Any], used: Mapping[str, Any]) -> str:
    """The four conclusions, first match from the top.  The used segment
    never decides alone; it can only veto."""

    if large(explore) and steady(explore, used):
        return "large"
    if small(explore) and not large(used):
        return "small"
    if direction_told(explore, used):
        return "direction"
    return "unclear"


# --- one cell ----------------------------------------------------------------------------------


Key = tuple[int, int]  # (T's session index, instrument id)


def positions_of(trades: Mapping[Key, Trade], hold: int) -> list[pr.Position]:
    """The bought names as the engine's positions, a share of 1 each."""

    out = []
    for (t, name), trade in trades.items():
        if trade.sale is None:
            continue
        value = trade.value
        out.append(
            pr.Position(
                0, name, 0.0, t + 1, t + hold, 1.0, 0.0,
                sold=trade.sale.session,
                proceeds=None if value is None else 1.0 + value,
                how=trade.sale.how,
            )
        )  # fmt: skip
    return out


def trades_block(trades: Mapping[Key, Trade], hold: int) -> dict[str, Any]:
    positions = positions_of(trades, hold)
    missed = Counter(t.buy.how for t in trades.values() if t.sale is None)
    sales = Counter(t.sale.how for t in trades.values() if t.sale is not None)
    stats = ec.first_only(positions)
    return {
        "due": len(trades),
        "bought": len(positions),
        "fill_rate": len(positions) / len(trades) if trades else None,
        "missed": dict(sorted(missed.items())),
        "sales": dict(sorted(sales.items())),
        **{key: stats.get(key) for key in ("trades", "win_rate", "expectancy")},
    }


def daily(
    names: Mapping[int, Sequence[int]], difference: Mapping[Key, float | None]
) -> dict[int, float]:
    """{T: the mean difference of its names}, the unsold left out."""

    out = {}
    for t, due in names.items():
        values = [v for name in due if (v := difference[t, name]) is not None]
        if values:
            out[t] = statistics.fmean(values)
    return out


def missed_block(
    prices: Prices, keys: Sequence[Key], base: Mapping[Key, Trade], method: str,
    hold: int, end: int,
) -> dict[str, Any]:  # fmt: skip
    """The names the baseline bought and the method could not: what they
    returned, and what they would have if the limit-up close had filled."""

    actual, imagined = [], []
    for t, name in keys:
        before = base[t, name].value
        sale = sale_leg(prices, name, t + hold, end, METHODS[method][1])
        if before is None or sale.price is None:
            continue
        actual.append(before)
        imagined.append(net_return(prices.quote(name, t + 1).close, sale.price))
    return {
        "count": len(keys),
        "baseline": ec._group(actual),
        "if_bought": ec._group(imagined),
    }


def method_block(
    prices: Prices, panel, top: Mapping[int, Sequence[int]],
    pool: Mapping[int, Sequence[int]], traded: Mapping[str, Mapping[Key, Trade]],
    method: str, hold: int, end: int,
) -> tuple[dict[str, Any], dict[str, dict[int, float]]]:  # fmt: skip
    base, mine = traded[BASELINE], traded[method]
    difference: dict[Key, float | None] = {}
    for key, trade in mine.items():
        if trade.sale is not None and base[key].sale is None:
            raise TimingError(f"{method} bought what the baseline could not: {key}")
        one, other = trade.value, base[key].value
        difference[key] = None if one is None or other is None else one - other
    keys = [(t, name) for t, due in top.items() for name in due]
    counted = [key for key in keys if difference[key] is not None]
    both = [k for k in counted if mine[k].sale is not None]
    missed = [k for k in counted if mine[k].sale is None and base[k].sale is not None]
    # The baseline sold at a limit-down close it might not have had.
    doubtful = {
        k for k in counted
        if base[k].sale is not None and base[k].sale.how == "close"
        and prices.close_at_limit(k[1], base[k].sale.session, 0)
    }  # fmt: skip
    absolute, whole = daily(top, difference), daily(pool, difference)
    rest = daily({t: [n for n in due if n not in top[t]] for t, due in pool.items()}, difference)  # fmt: skip
    less = {t: absolute[t] - whole[t] for t in absolute if t in whole}
    less_rest = {t: absolute[t] - rest[t] for t in absolute if t in rest}

    def dated(series: Mapping[int, float]):
        return [(panel.sessions[t], value) for t, value in series.items()]

    return {
        **trades_block({key: mine[key] for key in keys}, hold),
        "counted": len(counted),
        "unsold": len(keys) - len(counted),
        "per_trade": _mean([difference[k] for k in counted]),
        "from_bought": math.fsum(difference[k] for k in both) / len(counted),
        "from_missed": math.fsum(difference[k] for k in missed) / len(counted),
        "both_bought": ec._group([difference[k] for k in both]),
        "missed_names": missed_block(prices, missed, base, method, hold, end),
        "limit_down_closes": len(doubtful),
        "without_limit_down_closes": _mean(
            [difference[k] for k in counted if k not in doubtful]
        ),
        "absolute": series_block(dated(absolute), hold),
        "pool_mean": _mean(list(whole.values())),
        "less_pool": series_block(dated(less), hold),
        "less_rest_mean": _mean(list(less_rest.values())),
    }, {"absolute": absolute, "pool": whole}


def same_as_engine(
    prices: Prices, positions: Sequence[Any], hold: int, end: int
) -> int:
    """Every trade of the engine redone by the baseline's legs."""

    for p in positions:
        mine = trade_of(prices, p.instrument_id, p.bought - 1, hold, end, BASELINE)
        theirs = bb.trade_return(p)
        if mine.sale is None or mine.sale.session != p.sold:
            raise TimingError(f"not the engine's trade: {p}")
        if theirs is not None and not math.isclose(mine.value, theirs, abs_tol=1e-9):
            raise TimingError(f"not the engine's return: {p} {mine.value}")
    return len(positions)


def timing_cell(
    market, days: Sequence[bb.Day], statuses: Mapping[int, str], end: int,
    regimes_at: Mapping[date, str], pool: str, expected: Mapping[str, Any],
    stored: Mapping[str, Any], progress: Callable[[str], None] = lambda text: None,
) -> tuple[dict[str, Any], list[list[Any]], list[list[Any]]]:  # fmt: skip
    """One pool of one segment, its list dates and its trades.  ``expected``:
    #1697's cell, ``stored``: #1842's; nothing else is computed when the
    baseline differs from either."""

    hold, panel = HOLDS[pool], market.panel
    ended = bb.last_bars(panel, statuses)
    part = bb.baseline(
        market, days, statuses, end, regimes_at, progress, holds={pool: (hold,)}
    )
    grid = ec.grid_cell(part, days, pool, hold, panel, ended, end)
    problems = ec.differing(grid, expected) + ec.differing(grid, stored)
    if problems:
        raise TimingError(f"{pool}: not #1697's and #1842's cell: {problems[:10]}")
    prices = Prices(market, ended)
    checked = {
        key: same_as_engine(
            prices, part["variants"][f"{pool}:K{hold}:{key}"]["_positions"], hold, end
        )
        for key in ("top5", "pool")
    }
    names = due_names(days, pool, hold, end, panel, ended)
    top = {t: due[:TOP] for t, due in names.items()}
    traded = {
        method: {
            (t, name): trade_of(prices, name, t, hold, end, method)
            for t, due in names.items()
            for name in due
        }
        for method in METHODS
    }
    keys = [(t, name) for t, due in top.items() for name in due]
    out: dict[str, Any] = {
        "pool": pool,
        "hold": hold,
        "baseline_check": "same",
        "engine_trades_checked": checked,
        "first_list_date": panel.sessions[min(names)].isoformat(),
        "last_list_date": panel.sessions[max(names)].isoformat(),
        "list_dates": len(names),
        "pool_names": statistics.median(len(due) for due in names.values()),
        "methods": {
            BASELINE: trades_block({k: traded[BASELINE][k] for k in keys}, hold)
        },
    }
    series = {}
    for method in OTHERS:
        out["methods"][method], series[method] = method_block(
            prices, panel, top, names, traded, method, hold, end
        )
    by_date = [
        [panel.sessions[t].isoformat()]
        + [series[m][kind].get(t) for m in OTHERS for kind in ("absolute", "pool")]
        for t in names
    ]
    rows = []
    for t, name in keys:
        row = [panel.sessions[t].isoformat(), name]
        for method in METHODS:
            trade = traded[method][t, name]
            sale = None if trade.sale is None else trade.sale.how
            row += [trade.buy.how, sale, trade.value]
        rows.append(row)
    return out, by_date, rows


# --- the definitions -------------------------------------------------------------------------------


def definitions() -> dict[str, Any]:
    own = [
        Prices, buy_leg, sale_leg, net_return, Trade, trade_of, due_names, interval,
        trimmed_mean, series_block, apart, large, small, steady, direction_told, conclude, positions_of,
        trades_block, daily, missed_block, method_block, same_as_engine, timing_cell,
    ]  # fmt: skip
    imported = [
        mg.block_length, mg.circular_sums, mg.block_error, mg.remembered, nd.t_quantile,
    ]  # fmt: skip
    return {
        "version": VERSION,
        "design": DESIGN,
        "proposal": PROPOSAL,
        "decision": DECISION,
        "methods": METHODS,
        "judged": JUDGED,
        "alpha": ALPHA,
        "tests": TESTS,
        "power": mg.POWER,
        "meaningful": MEANINGFUL,
        "wide_block": mg.WIDE_BLOCK,
        "trimmed": TRIMMED,
        "entry_compare": ec.definitions_sha256(),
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


# --- the runs --------------------------------------------------------------------------------------------


def _segment_days(lists: Path, segment: str, panel) -> tuple[list[bb.Day], int]:
    stored = ec.read_json(lists / mb.LISTS / f"{segment}.json")
    end = bb.segment_end(
        panel.sessions, next(s for s in bb.SEGMENTS if s.key == segment)
    )
    return mb.days_of(stored["days"], segment), end


def _new(out: Path, *read_only: Path) -> None:
    if any(out.resolve().is_relative_to(folder.resolve()) for folder in read_only):
        raise TimingError("--out is inside an evidence directory (read only)")
    if out.exists() and any(out.iterdir()):
        raise TimingError("--out is not empty; use a new one")
    out.mkdir(parents=True, exist_ok=True)


def inventory(
    db: Path, out: Path, lists: Path, first_t: date = bb.FIRST_T
) -> dict[str, Any]:
    _new(out, lists)
    copy = pr.copy_facts(db)
    result: dict[str, Any] = {
        "latest": copy["latest"],
        "lists_1842_sha256": mb.verify_lists(lists),
        "cells": {},
    }
    market, statuses = ec.load_market(db, out, first_t)
    prices = Prices(market, bb.last_bars(market.panel, statuses))
    for segment in SEGMENTS:
        days, end = _segment_days(lists, segment, market.panel)
        for pool, hold in HOLDS.items():
            names = due_names(days, pool, hold, end, market.panel, prices.ended)
            top = {t: due[:TOP] for t, due in names.items()}
            result["cells"][f"{segment}-{pool}"] = {
                "list_dates": len(names),
                "top5": inventory_block(prices, top, hold, end),
                "pool": inventory_block(prices, names, hold, end),
            }
    ec.write_json(out / "inventory.json", result)
    return result


def run(
    db: Path, out: Path, lists: Path, evidence: Path,
    segments: Sequence[str] = SEGMENTS, pools: Sequence[str] = tuple(HOLDS),
    first_t: date = bb.FIRST_T, progress: Callable[[str], None] = lambda text: None,
) -> dict[tuple[str, str], dict[str, Any]]:  # fmt: skip
    if not DECISION:
        raise TimingError("the definitions are not approved yet")
    started, timings = time.monotonic(), {}
    _new(out, lists, evidence)
    copy = pr.copy_facts(db)
    source = {
        "latest": copy["latest"],
        "alembic": copy["alembic"],
        "first_t": first_t.isoformat(),
        "definitions_sha256": definitions_sha256(),
        "tool_commit": lib._load("explore_research").tool_commit(),
        "evidence_1842_sha256": {
            **mb.verify_lists(lists),
            **mg.verify_1875(
                lists, [f"run1/cells/{s}-{p}.json" for s in segments for p in pools]
            ),
        },
        "evidence_1697_sha256": hp.verify_inputs(evidence),
    }
    grids = ec.read_json(evidence / "run" / "tables.json")["segments"]
    tick = time.monotonic()
    market, statuses = ec.load_market(db, out, first_t)
    regimes_at = bb.regimes_by_day(market.panel)
    timings["load_market"] = time.monotonic() - tick
    cells = {}
    for segment in segments:
        days, end = _segment_days(lists, segment, market.panel)
        for pool in pools:
            tick = time.monotonic()
            name = f"{segment}-{pool}"
            cell, by_date, rows = timing_cell(
                market, days, statuses, end, regimes_at, pool,
                grids[segment]["pools"][pool][str(HOLDS[pool])],
                ec.read_json(lists / "run1" / "cells" / f"{name}.json")["baseline_1697"],
                progress,
            )  # fmt: skip
            cells[segment, pool] = {"source": source, "segment": segment, **cell}
            ec.write_json(out / "cells" / f"{name}.json", cells[segment, pool])
            mg.write_rows(
                out / "daily" / f"{name}.csv",
                ["list_date", *(f"{m}_{k}" for m in OTHERS for k in ("top5", "pool"))],
                by_date,
            )
            mg.write_rows(
                out / "trades" / f"{name}.csv",
                ["list_date", "instrument_id",
                 *(f"{m}_{k}" for m in METHODS for k in ("buy", "sale", "net"))],
                rows,
            )  # fmt: skip
            timings[name] = time.monotonic() - tick
            progress(f"{name}: {timings[name]:.0f}s")
    if len(cells) == len(SEGMENTS) * len(HOLDS):
        found = verdicts(cells)
        ec.write_json(out / "verdict.json", {"source": source, "conclusions": found})
        (out / "summary.md").write_text(
            markdown(list(cells.values()), found, source), encoding="utf-8"
        )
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


# --- the report -----------------------------------------------------------------------------------------------

METHOD_NAMES = {
    BASELINE: "現行：隔天開盤買、第 K 根收盤賣",
    "a": "甲：隔天收盤買、第 K 根收盤賣",
    "b": "乙：隔天開盤買、下一根開盤賣",
    "c": "丙：隔天收盤買、下一根開盤賣",
}
SHORT = {BASELINE: "現行", "a": "甲", "b": "乙", "c": "丙"}
RESULTS = {
    "large": "分得出而且夠大",
    "small": "可以排除有意義的差距",
    "direction": "分得出方向，平均不到界線",
    "unclear": "分不出來",
}
KINDS = {"absolute": "絕對", "less_pool": "減同池"}


def verdicts(cells: Mapping[tuple[str, str], Mapping[str, Any]]) -> list[dict]:
    out = []
    for pool, hold in HOLDS.items():
        for method in OTHERS:
            explore, used = (cells[s, pool]["methods"][method] for s in SEGMENTS)
            out.append(
                {
                    "pool": pool,
                    "hold": hold,
                    "method": method,
                    "judged": method in JUDGED,
                    **{k: conclude(explore[k], used[k]) for k in KINDS},
                    "direction_told": {
                        k: direction_told(explore[k], used[k]) for k in KINDS
                    },
                    "explore_mean": explore["absolute"]["main"]["mean"],
                    "used_mean": used["absolute"]["main"]["mean"],
                }
            )
    return out


_pct, _points = ec._pct, ec._points


def _range(one: Mapping[str, Any], prefix: str = "") -> str:
    if "error" not in one:
        return "樣本不足"
    return f"{_points(one[prefix + 'low'])}～{_points(one[prefix + 'high'])}"


def _head(cell: Mapping[str, Any]) -> list[str]:
    return [hp.SEGMENTS[cell["segment"]], hp.POOLS[cell["pool"]]]


def verdict_table(found: Sequence[Mapping[str, Any]]) -> list[str]:
    return hp.table(
        ["池", "K", "時點", "結論（絕對的差）", "方向分不分得出", "減同池（只描述）", "探索段每筆差", "已用段每筆差"],
        [
            [hp.POOLS[v["pool"]], v["hold"],
             SHORT[v["method"]] + ("" if v["judged"] else "（只描述）"),
             RESULTS[v["absolute"]],
             "分得出" if v["direction_told"]["absolute"] else "分不出",
             RESULTS[v["less_pool"]],
             _points(v["explore_mean"]), _points(v["used_mean"])]
            for v in found
        ],
    )  # fmt: skip


def fills_table(cells: Sequence[Mapping[str, Any]]) -> list[str]:
    rows = []
    for cell in cells:
        for method, m in cell["methods"].items():
            missed, sales = m["missed"], m["sales"]
            rows.append(
                [*_head(cell), SHORT[method], m["due"], m["bought"],
                 _pct(m["fill_rate"], 1),
                 "／".join(str(missed.get(k, 0)) for k in ("limit_up", "limit_up_close", "not_tradable")),
                 sales.get("delayed", 0), sales.get("unsold", 0), m["trades"],
                 _pct(m["win_rate"], 1), _pct(m["expectancy"])]
            )  # fmt: skip
    return hp.table(
        ["段", "池", "時點", "應買", "買進", "成交率",
         "沒買到：一字鎖漲停／收盤在漲停價／不能買", "順延賣出", "段末沒賣掉",
         "筆數（第一筆）", "勝率", "淨期望"],
        rows,
    )  # fmt: skip


def gap_table(cells: Sequence[Mapping[str, Any]]) -> list[str]:
    rows = []
    for cell in cells:
        for method in OTHERS:
            for kind, label in KINDS.items():
                b = cell["methods"][method][kind]
                main, wide = b["main"], b["wide"]
                rows.append(
                    [*_head(cell), SHORT[method], label, main["days"],
                     _points(main["mean"]), _range(main), _range(main, "shared_"),
                     _range(wide, "shared_"),
                     "—" if "error" not in main else f"{main['detectable'] * 100:.2f}",
                     _points(b["trimmed"]), _pct(b["better_days"], 1)]
                )  # fmt: skip
    return hp.table(
        ["段", "池", "時點", "差", "名單日", "平均", "95% 區間", "校正後區間",
         "校正後區間（60 日區塊）", "最小可偵測差距", "去掉差距最大的 1% 名單日",
         "比現行好的名單日"],
        rows,
    )  # fmt: skip


def split_table(cells: Sequence[Mapping[str, Any]]) -> list[str]:
    rows = []
    for cell in cells:
        for method in OTHERS:
            m = cell["methods"][method]
            missed = m["missed_names"]
            rows.append(
                [*_head(cell), SHORT[method], m["counted"], _points(m["per_trade"]),
                 _points(m["from_bought"]), _points(m["from_missed"]),
                 _pct(m["both_bought"]["win_rate"], 1), missed["count"],
                 _pct(missed["baseline"]["mean"]), _pct(missed["if_bought"]["mean"]),
                 _points(m["pool_mean"]), _points(m["less_rest_mean"]),
                 f"{_points(m['without_limit_down_closes'])}（{m['limit_down_closes']}）"]
            )  # fmt: skip
    return hp.table(
        ["段", "池", "時點", "計入筆數", "每筆差", "其中買到的", "其中沒買到的",
         "買到的比現行好的比例", "沒買到筆數", "沒買到的照現行買", "沒買到的如果收盤買得到",
         "同池全部的差", "減同池其餘", "去掉現行賣在跌停價的（筆數）"],
        rows,
    )  # fmt: skip


def year_table(cells: Sequence[Mapping[str, Any]]) -> list[str]:
    rows = []
    for cell in cells:
        methods = cell["methods"]
        for year, one in methods["a"]["absolute"]["years"].items():
            rows.append(
                [*_head(cell), year, one["list_dates"]]
                + [
                    _points(methods[m][k]["years"].get(year, {}).get("mean"))
                    for m in OTHERS
                    for k in KINDS
                ]
            )
    return hp.table(
        ["段", "池", "年", "名單日",
         *(f"{SHORT[m]}：{label}" for m in OTHERS for label in KINDS.values())],
        rows,
    )  # fmt: skip


def markdown(
    cells: Sequence[Mapping[str, Any]],
    found: Sequence[Mapping[str, Any]],
    source: Mapping[str, Any],
) -> str:
    lines = [
        f"# 買賣時點（{TOOL} 第 {VERSION} 版，#{DESIGN}）",
        "",
        f"**{LABEL}。**",
        "",
        f"- 定義：[草案]({PROPOSAL})、[決定]({DECISION})",
        f"- `tool_commit` `{source['tool_commit']}`；`definitions_sha256` "
        f"`{source['definitions_sha256']}`",
        f"- 研究 DB：最新交易日 {source['latest']}，alembic `{source['alembic']}`",
        "- 現行那一格和 #1697、#1842 的同一格完全相同。驗證段沒有讀報酬。",
        *(f"- {name}" for name in METHOD_NAMES.values()),
        "",
    ]
    for title, table in (
        ("結論（條件事先寫死）", verdict_table(found)),
        ("成交與每筆", fills_table(cells)),
        ("和現行的每筆差（百分點），以名單日為單位", gap_table(cells)),
        ("逐筆拆帳（百分點）", split_table(cells)),
        ("逐年的每筆差（百分點），只算描述", year_table(cells)),
    ):
        lines += [f"## {title}", "", *table, ""]
    return "\n".join(lines)


# --- the command line --------------------------------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"{TOOL}.py", description=__doc__)
    parser.add_argument("step", choices=("inventory", "run"))
    parser.add_argument("--db", required=True, help="the research DB (read only)")
    parser.add_argument("--out", required=True, help="a new directory")
    parser.add_argument("--lists", required=True, help="evidence/1842 (read only)")
    parser.add_argument("--evidence", help="evidence/1697 (read only); run needs it")
    parser.add_argument("--segment", choices=SEGMENTS, action="append")
    parser.add_argument("--pool", choices=tuple(HOLDS), action="append")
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
    if args.step == "run" and not args.evidence:
        parser.error("run needs --evidence")
    db, out, lists = Path(args.db), Path(args.out), Path(args.lists)
    problems = lib._load("exit_research").refusals(db, args.min_free_gb)
    if problems:
        print(json.dumps({"refused": problems}))
        return 2
    try:
        with mb.reading(db):
            if args.step == "inventory":
                inventory(db, out, lists, args.first)
            else:
                run(
                    db, out, lists, Path(args.evidence), args.segment or SEGMENTS,
                    args.pool or tuple(HOLDS), args.first,
                    progress=lambda text: print(text, file=sys.stderr, flush=True),
                )  # fmt: skip
    except TimingError as error:
        print(json.dumps({"stopped": str(error)}, ensure_ascii=False))
        return 3
    print(json.dumps({"out": args.out}))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
