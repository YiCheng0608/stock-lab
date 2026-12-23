"""第 2 版判定：兩段合併 t (#1839, docs/spec/evidence.md 新策略探索「判定」).

For hypotheses registered after #1839 only.  ``explore_research.explore_judge``
is 第 1 版: it is unchanged, and it stays the verdict of everything registered
before and of the holdings not listed in ``HOLDS`` (trades: ``TRADE_HOLDS``).  A
tool that uses this module puts ``JUDGE_VERSION``, the holds and the functions it
calls in its own ``definitions_sha256``.

``calendar_series`` is 逐筆評估's series for 第 2 版: the trades held on each
session as one portfolio, so its t needs no overlap correction.
"""

from __future__ import annotations

import math
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import evidence_lib as lib  # noqa: E402
import explore_research as ex  # noqa: E402
import portfolio_research as pr  # noqa: E402

JUDGE_VERSION = 2
HOLDS = (10, 20, 60)  # daily portfolios: what #1827 measured and accepted
TRADE_HOLDS = (10, 20)  # 逐筆: #1839 measured 60 at 3.54% by chance in 100, over 3%


# --- the verdict ------------------------------------------------------------------


def combined_t(n1: int, t1: float | None, n2: int, t2: float | None) -> float | None:
    """(√n1·t1 + √n2·t2) ÷ √(n1 + n2); None when either t is missing."""

    if t1 is None or t2 is None:
        return None
    return (math.sqrt(n1) * t1 + math.sqrt(n2) * t2) / math.sqrt(n1 + n2)


def exploration_side(report: Mapping[str, Any], name: str) -> dict[str, Any]:
    """``name``'s days and t in the exploration report that
    ``explore_research.validation_problems`` has checked and returned."""

    row = (report.get("hypotheses") or {}).get(name) or {}
    excess = row.get("excess") or {}
    side = {"days": excess.get("days"), "t": excess.get("t")}
    if row.get("verdict") != ex.EXPLORATION_PASSED:
        raise ValueError(f"{name} did not pass the exploration in this report")
    _check_side(side)
    return side


def _check_side(side: Mapping[str, Any]) -> None:
    days, t = side.get("days"), side.get("t")
    if not days or days < ex.MIN_SEGMENT_DAYS[ex.EXPLORATION]:
        raise ValueError(f"the exploration has {days} days")
    if t is None or not t >= ex.MIN_T:
        raise ValueError(f"the exploration's t is {t}: it cannot have passed")


def combined_judge(
    stage: str,
    days: int,
    has_delisted: bool,
    excess: Mapping[str, Any],
    absolute: float | None,
    hold: int,
    exploration: Mapping[str, Any] | None = None,
    min_t: float | None = None,
) -> str:
    """The docs 判定 第 2 版 table, first matching row from the top.

    The exploration is 第 1 版's, at t ≥ 2.  The validation needs ``exploration``
    (``exploration_side``) and ``min_t`` =
    ``explore_research.validation_min_t(<all registered so far>)``: neither has a
    default, since 2 would pass a combined t the exploration alone brings there; n is the
    days of the series each t is of."""

    if hold not in HOLDS:
        raise ValueError(f"a holding of {hold!r} keeps 第 1 版 (HOLDS {HOLDS})")
    if stage == ex.EXPLORATION:
        return ex.explore_judge(stage, days, has_delisted, dict(excess), absolute)
    if exploration is None:
        raise ValueError("the validation needs the exploration's days and t")
    if min_t is None:
        raise ValueError("the validation needs min_t (validation_min_t)")
    _check_side(exploration)
    if days < ex.MIN_SEGMENT_DAYS[stage] or not has_delisted:
        return ex.UNDECIDED
    mean, t = excess.get("mean"), excess.get("t")
    if mean is not None and mean < 0:
        return ex.REVERSED
    both = combined_t(exploration["days"], exploration["t"], excess.get("days") or 0, t)
    if mean is None or not mean > 0 or both is None:
        return ex.VALIDATION_FAILED
    if absolute is None or not absolute > 0:
        return ex.VALIDATION_FAILED
    return ex.PASSED if both >= min_t else ex.FORWARD_WATCH


# --- 逐筆評估: the trades as one daily portfolio --------------------------------------


def day_parts(marks: Iterable[float], net: float) -> list[float]:
    """A trade's return on each session held.  ``marks`` are its returns to the
    close of every session before the exit; the exit's part is what is left, so
    the parts sum to ``net``."""

    parts, before = [], 0.0
    for mark in marks:
        parts.append(mark - before)
        before = mark
    return [*parts, net - before]


def _closes(
    panel: lib.Panel, item: lib.Series, e: int, x: int, bought: float
) -> list[float]:
    """The returns to the closes of sessions ``e``..``x`` − 1 on ``bought`` (slippage in),
    the buying fee off; a session that cannot trade keeps the one before."""

    marks: list[float] = []
    mark = -pr.FEE
    for s in range(e, x):
        at = item.position.get(panel.sessions[s])
        if at is not None and item.close[at] > 0 and not item.is_suspended(at):
            mark = item.close[at] / bought - 1.0 - pr.FEE
        marks.append(mark)
    return marks


def trade_parts(panel: lib.Panel, trade: Mapping[str, Any], e: int, x: int):
    """``day_parts`` of a filled ``trade_research`` trade."""

    item = panel.series[trade["instrument_id"]]
    bought = trade["fill_price"] * (1.0 + pr.SLIPPAGE)
    return day_parts(_closes(panel, item, e, x, bought), trade["net"])


def population_marks(
    panel: lib.Panel, members: Iterable[tuple[lib.Series, int]], e: int, x: int
) -> list[float]:
    """The mean ``_closes`` of the names ``trade_research.baseline`` buys at
    ``e``'s open."""

    day, total, count = panel.sessions[e], [0.0] * (x - e), 0
    for item, _at in members:
        at = item.position.get(day)
        if at is None or item.is_suspended(at):
            continue
        if not (item.open[at] > 0 and item.close[at] > 0):
            continue
        count += 1
        bought = item.open[at] * (1.0 + pr.SLIPPAGE)
        for k, mark in enumerate(_closes(panel, item, e, x, bought)):
            total[k] += mark
    return [value / count for value in total] if count else []


def calendar_series(
    trades: Sequence[Mapping[str, Any]],
    sessions: Sequence[date],
    first: int,
    last: int,
    hold: int,
    parts: Callable[[Mapping[str, Any], int, int], Sequence[float]],
    population: Callable[[int, int, int], Sequence[float]],
) -> dict[str, list[float]]:
    """{"absolute", "excess"}: one value for every session ``first``..``last``.

    Each signal date is one of ``hold`` equal shares: its filled trades'
    ``parts(trade, e, x)`` are averaged, the dates held are summed and divided
    by ``hold``; a session with nothing held is 0.  ``population(s, e, x)`` is
    ``population_marks`` of signal session ``s`` to at least ``x`` − 1.

    So each series' sum × ``hold`` is the sum of 第 1 版's signal-date means
    (``trade_research.series``): the signs are the same, only the t differs."""

    if hold not in TRADE_HOLDS:
        raise ValueError(f"trades held {hold!r} keep 第 1 版 ({TRADE_HOLDS})")
    index = {day: s for s, day in enumerate(sessions)}
    days: dict[date, list[Mapping[str, Any]]] = defaultdict(list)
    for trade in trades:
        if trade["net"] is not None:
            days[trade["signal_date"]].append(trade)
    absolute, excess = [0.0] * (last - first + 1), [0.0] * (last - first + 1)
    for day, filled in sorted(days.items()):
        compared = sum(trade["excess"] is not None for trade in filled)
        for trade in filled:
            e, x = index[trade["fill_date"]], index[trade["exit_date"]]
            if not first <= e <= x <= last:
                raise ValueError(f"a trade of {day} is held outside the segment")
            mine = parts(trade, e, x)
            for k, value in enumerate(mine, e - first):
                absolute[k] += value / len(filled) / hold
            if trade["excess"] is None:
                continue
            marks = population(index[day], e, x)[: x - e]
            others = day_parts(marks, trade["net"] - trade["excess"])
            for k, (a, b) in enumerate(zip(mine, others, strict=True), e - first):
                excess[k] += (a - b) / compared / hold
    return {"absolute": absolute, "excess": excess}


def trade_series(
    ctx: Any, trades: Sequence[Mapping[str, Any]], first: int, last: int, hold: int
) -> dict[str, list[float]]:
    """``calendar_series`` of ``trade_research``'s trades in its context."""

    panel = ctx.panel
    marks: dict[tuple[int, int], list[float]] = {}

    def population(s: int, e: int, x: int) -> list[float]:
        found = marks.get((s, e))
        if found is None or len(found) < x - e:
            for key in [key for key in marks if key[0] != s]:
                del marks[key]  # one signal date at a time
            reach = max(x, min(e + hold, last))
            found = marks[s, e] = population_marks(panel, ctx.universe(s), e, reach)
        return found

    return calendar_series(
        trades,
        panel.sessions,
        first,
        last,
        hold,
        lambda trade, e, x: trade_parts(panel, trade, e, x),
        population,
    )


def series_numbers(series: Mapping[str, list[float]]) -> dict[str, Any]:
    """The judged numbers: ``excess`` (days, mean, annual, t) and ``absolute``."""

    absolute = series["absolute"]
    return {
        "excess": pr.excess_metrics(series["excess"]),
        "absolute": {
            "days": len(absolute),
            "mean": math.fsum(absolute) / len(absolute) if absolute else None,
        },
    }
