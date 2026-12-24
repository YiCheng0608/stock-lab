"""Did the news AI's positive／negative call say anything about the next 1, 5
and 20 sessions (#1871)?

只列不判: a description.  No hypothesis is registered, no score, list or prompt
is changed.  Read only (``mode=ro`` + ``query_only``) on a
``tools/ops/copy_db.py`` copy, refused as ``same_pool_compare.refusals``.

An event is one stock, one entry session, one direction.  The entry is the
first 09:00 open strictly after the call was stored (``llm_run_at``), never the
publication.  The items of one stock and entry are merged; both directions
among them is a conflict, counted and left out.  The return is
``evidence_lib.forward_return`` (adjusted, entry open + 5 bps to the N-th
close) less the same-day mean of ``evidence_lib.universe``; a missing price
stays missing and a window past the copy's last session is pending.

The statistic is per entry session: the mean of the day's positive events less
the mean of its negative ones, then the mean and ``evidence_lib.t_stat`` of the
days with ``overlap=N``.  A news item is never an independent sample.

Two stages, so the plan can be fixed before a result exists:

``--stage power``    counts and the detectable difference.  The noise is taken
                     from the same stocks and directions moved back a whole
                     number of sessions, far enough that no price of the event
                     window is a return here.
``--stage measure``  the returns; needs ``--plan`` and the ``--plan-sha256``
                     published before it, and stops when they differ.

The outputs carry no clock (``timings.json`` apart): a rerun is byte-identical.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import statistics
import sys
import time
from bisect import bisect_right
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backtest_baseline as bb  # noqa: E402
import evidence_lib as lib  # noqa: E402
import portfolio_research as pr  # noqa: E402
import same_pool_compare as sp  # noqa: E402

VERSION = 1
TOOL = "news_direction"
ISSUE = "https://github.com/YiCheng0608/stock-lab/issues/1871"

POSITIVE, NEGATIVE = "positive", "negative"
SIGNS = {POSITIVE: 1, NEGATIVE: -1}
HORIZONS = (1, 5, 20)
JUDGED = (1, 5)  # the horizons the conclusion reads
OFFICIAL = "official_disclosure"
OPEN_UTC = timedelta(hours=1)  # 09:00 Taipei; llm_run_at is UTC-naive
LOAD_DAYS = 800  # calendar days of bars before the first entry (the shifts)
MIN_LOTS = lib.DEFAULT_MIN_LOTS
COST = lib.DEFAULT_COST_BPS / 10_000.0
MEANINGFUL = COST  # a spread under one round trip pays for no trade
ALPHA = 0.05 / len(JUDGED)  # two-sided, Bonferroni over JUDGED
POWER = 0.80
MIN_INDEPENDENT = 5  # non-overlapping windows; fewer is listed only
SHIFT_STEP = 5
MOVES = {1: 0.02, 5: 0.05}  # the move before the entry: bins at ± these

CAN, CANNOT, UNCLEAR = "方向有分辨力", "沒有分辨力", "量不出來"


# --- the events ---------------------------------------------------------------


@dataclass(frozen=True)
class Call:
    """One item's first stored direction under one prompt version."""

    news_id: int
    version: str
    run_at: datetime
    direction: str
    official: bool
    rule: frozenset[str]  # news_items.symbols_json: what the score reads
    ai: frozenset[str]  # the stocks the AI named


@dataclass(frozen=True)
class Event:
    instrument_id: int
    entry: int  # position in the panel's sessions
    direction: str
    items: int


def read_calls(con) -> tuple[list[Call], dict[str, int]]:
    """Every ``done`` positive／negative call of an active, verified item (the
    filter of ``worker.candidates._news_inputs``), oldest first."""

    calls, counts = [], Counter()
    for (
        news_id,
        version,
        run_at,
        direction,
        ai,
        rule,
        kind,
        status,
        checked,
    ) in con.execute(
        "select r.news_item_id, r.prompt_version, r.llm_run_at, "
        "r.ai_impact_direction, sl_json(r.ai_symbol_candidates_json), "
        "sl_json(n.symbols_json), n.source_kind, n.status, n.time_consistency "
        "from news_llm_results r join news_items n on n.id = r.news_item_id "
        "where r.llm_status = 'done' order by r.llm_run_at, r.id"
    ):
        counts["done"] += 1
        if direction not in SIGNS:
            counts["no_direction"] += 1
            continue
        if status != "active" or checked != "verified":
            counts["not_active_or_verified"] += 1
            continue
        call = Call(
            news_id,
            version,
            datetime.fromisoformat(str(run_at)),
            direction,
            kind == OFFICIAL,
            frozenset(str(token) for token in json.loads(rule or "[]") or []),
            frozenset(str(row["symbol"]) for row in json.loads(ai or "[]") or []),
        )
        counts["directional"] += 1
        if not call.rule | call.ai:
            counts["no_stock"] += 1
            continue
        calls.append(call)
    return calls, dict(counts)


def first_calls(calls: Iterable[Call]) -> list[Call]:
    """One call an item: the first stored, a later prompt's is a repeat."""

    kept: dict[int, Call] = {}
    for call in sorted(calls, key=lambda call: (call.run_at, call.version)):
        kept.setdefault(call.news_id, call)
    return list(kept.values())


def entry_index(run_at: datetime, sessions: Sequence[date]) -> int:
    """The first session whose 09:00 open is after ``run_at``; ``len(sessions)``
    when the copy has none yet."""

    day = (run_at + timedelta(hours=8)).date()
    at = bisect_right(sessions, day)
    if at and sessions[at - 1] == day:
        opens = datetime(day.year, day.month, day.day) + OPEN_UTC
        if run_at < opens:
            return at - 1
    return at


def token_ids(panel: lib.Panel) -> dict[str, list[int]]:
    """``worker.candidates._news_inputs``' keys: the symbol and exchange:symbol."""

    out: dict[str, list[int]] = defaultdict(list)
    for instrument_id, (exchange, symbol, _name) in sorted(panel.symbols.items()):
        out[symbol].append(instrument_id)
        out[f"{exchange}:{symbol}"].append(instrument_id)
    return out


def build_events(
    calls: Iterable[Call],
    panel: lib.Panel,
    tokens: Mapping[str, Sequence[int]],
    stocks: Callable[[Call], Iterable[str]] = lambda call: call.rule | call.ai,
) -> tuple[list[Event], dict[str, int]]:
    """The events of ``calls`` and what was left out.  A token of two ids (a
    transferred stock) is the one with a bar on the session before the entry."""

    counts = Counter()
    merged: dict[tuple[int, int], Counter] = defaultdict(Counter)
    for call in calls:
        entry = entry_index(call.run_at, panel.sessions)
        found = set()
        for token in sorted(stocks(call)):
            ids = tokens.get(token, ())
            if not ids:  # the AI names many TPEx stocks TWSE; a symbol is unique
                ids = tokens.get(token.rpartition(":")[2], ())
                counts["other_exchange"] += bool(ids)
            if not ids:
                counts["not_a_stock"] += 1  # an ETF, or a symbol nobody has
                continue
            if len(ids) > 1 and entry:
                before = panel.sessions[entry - 1]
                ids = [i for i in ids if before in panel.series[i].position] or ids
            found.add(ids[0])
        for instrument_id in found:
            merged[(entry, instrument_id)][call.direction] += 1
    events = []
    for (entry, instrument_id), seen in sorted(merged.items()):
        if len(seen) > 1:
            counts["conflict"] += 1
            continue
        ((direction, items),) = seen.items()
        events.append(Event(instrument_id, entry, direction, items))
    counts["events"] = len(events)
    return events, dict(counts)


# --- the returns ----------------------------------------------------------------


class Prices:
    """Returns against the day's universe, by the session before the entry."""

    def __init__(self, market) -> None:
        self.market = market
        self.panel: lib.Panel = market.panel
        self._members: dict[int, dict[int, int]] = {}
        self._means: dict[tuple[str, int, int], float | None] = {}

    def members(self, t: int) -> dict[int, int]:
        """{instrument: bar position} of the universe on session ``t``."""

        if t not in self._members:
            self._members[t] = {
                item.instrument_id: at
                for item, at in lib.universe(
                    self.panel, self.panel.sessions[t], MIN_LOTS
                )
            }
        return self._members[t]

    def forward(self, instrument_id: int, t: int, hold: int) -> float | None:
        item = self.panel.series[instrument_id]
        at = item.position.get(self.panel.sessions[t])
        return None if at is None else lib.forward_return(item, at, hold)

    def move(self, instrument_id: int, t: int, back: int) -> float | None:
        """Close of ``t - back`` to the close of ``t``: known before the entry."""

        item = self.panel.series[instrument_id]
        at = item.position.get(self.panel.sessions[t])
        if (
            at is None
            or at < back
            or item.session[at] - item.session[at - back] != back
        ):
            return None
        start, end = item.close[at - back], item.close[at]
        return end / start - 1.0 if start > 0 and end > 0 else None

    def gap(self, instrument_id: int, t: int) -> float | None:
        """Close of ``t`` to the entry's open."""

        item = self.panel.series[instrument_id]
        at = item.position.get(self.panel.sessions[t])
        if at is None or at + 1 >= len(item.dates):
            return None
        if item.session[at + 1] - item.session[at] != 1:
            return None
        start, end = item.close[at], item.open[at + 1]
        return end / start - 1.0 if start > 0 and end > 0 else None

    def _excess(self, name: str, read, instrument_id: int, t: int, n: int):
        value = read(instrument_id, t, n)
        if value is None:
            return None
        key = (name, t, n)
        if key not in self._means:
            values = [read(other, t, n) for other in self.members(t)]
            values = [v for v in values if v is not None]
            self._means[key] = statistics.fmean(values) if values else None
        mean = self._means[key]
        return None if mean is None else value - mean

    def excess(self, instrument_id: int, t: int, hold: int) -> float | None:
        return self._excess("forward", self.forward, instrument_id, t, hold)

    def excess_move(self, instrument_id: int, t: int, back: int) -> float | None:
        return self._excess("move", self.move, instrument_id, t, back)

    def excess_gap(self, instrument_id: int, t: int) -> float | None:
        def read(i: int, at: int, _n: int) -> float | None:
            return self.gap(i, at)

        return self._excess("gap", read, instrument_id, t, 0)

    def locked(self, instrument_id: int, t: int) -> bool:
        """The entry session never left its limit: up, no one could buy; down,
        no one could sell."""

        if t + 1 >= len(self.panel.sessions):
            return False  # no entry yet
        quote = self.market.quote(instrument_id, t + 1)
        return quote is not None and (quote.locked_up or quote.locked_down)


@dataclass
class Row:
    """One event at one horizon."""

    event: Event
    status: str  # measured, pending, no_price
    value: float | None = None  # excess
    gross: float | None = None  # the holder's own return before costs


def measure_events(
    events: Iterable[Event], prices: Prices, hold: int, shift: int = 0
) -> list[Row]:
    """The events ``shift`` sessions earlier (0: as they were)."""

    last = len(prices.panel.sessions) - 1
    rows = []
    for event in events:
        t = event.entry - 1 - shift
        if t + hold > last:
            rows.append(Row(event, "pending"))
            continue
        value = prices.excess(event.instrument_id, t, hold) if t >= 0 else None
        if value is None:
            rows.append(Row(event, "no_price"))
            continue
        gross = prices.forward(event.instrument_id, t, hold)
        rows.append(Row(event, "measured", value, gross))
    return rows


def by_day(rows: Iterable[Row], field: str = "value") -> dict[int, dict[str, list]]:
    days: dict[int, dict[str, list]] = defaultdict(lambda: {POSITIVE: [], NEGATIVE: []})
    for row in rows:
        if row.status == "measured":
            days[row.event.entry][row.event.direction].append(getattr(row, field))
    return dict(sorted(days.items()))


def spreads(days: Mapping[int, Mapping[str, Sequence[float]]]) -> dict[int, float]:
    """{entry: positive mean − negative mean} of the days with both."""

    return {
        entry: statistics.fmean(day[POSITIVE]) - statistics.fmean(day[NEGATIVE])
        for entry, day in days.items()
        if day[POSITIVE] and day[NEGATIVE]
    }


# --- statistics -------------------------------------------------------------------


def _t_cdf(x: float, df: float) -> float:
    """Student's t, Simpson's rule on the density from 0."""

    scale = math.exp(math.lgamma((df + 1) / 2) - math.lgamma(df / 2)) / math.sqrt(
        df * math.pi
    )
    steps = 2000
    width = abs(x) / steps

    def density(k: int) -> float:
        return (1 + (k * width) ** 2 / df) ** (-(df + 1) / 2)

    total = density(0) + density(steps)
    total += 4 * sum(density(k) for k in range(1, steps, 2))
    total += 2 * sum(density(k) for k in range(2, steps, 2))
    area = scale * total * width / 3
    return 0.5 + area if x >= 0 else 0.5 - area


def t_quantile(p: float, df: float) -> float:
    """For p in [0.5, 1)."""

    low, high = 0.0, 1.0
    while _t_cdf(high, df) < p:
        high *= 2
    for _ in range(60):
        middle = (low + high) / 2
        low, high = (middle, high) if _t_cdf(middle, df) < p else (low, middle)
    return (low + high) / 2


def series_block(values: Sequence[float], hold: int) -> dict[str, Any]:
    """Mean, t and interval of a daily series; ``windows`` non-overlapping."""

    windows = len(values) // hold
    out: dict[str, Any] = {"days": len(values), "windows": windows}
    if not values:
        return out
    out["mean"] = statistics.fmean(values)
    t = lib.t_stat(values, overlap=hold)
    if t is None or windows < 2:
        return out
    error = statistics.stdev(values) / math.sqrt(len(values) / hold)
    critical = t_quantile(1 - ALPHA / 2, windows - 1)
    out.update(
        t=t,
        error=error,
        critical=critical,
        low=out["mean"] - critical * error,
        high=out["mean"] + critical * error,
    )
    return out


def conclude(blocks: Mapping[int, Mapping[str, Any]]) -> str:
    """The plan's rule on the main spread at ``JUDGED``."""

    usable = {
        hold: block
        for hold, block in blocks.items()
        if hold in JUDGED and block["windows"] >= MIN_INDEPENDENT and "t" in block
    }
    if any(block["t"] >= block["critical"] for block in usable.values()):
        return CAN
    if len(usable) == len(JUDGED) and all(
        block["high"] < MEANINGFUL for block in usable.values()
    ):
        return CANNOT
    return UNCLEAR


def detectable(error: float, windows: int) -> float:
    """The true difference found with ``POWER`` at ``ALPHA`` two-sided."""

    df = windows - 1
    return (t_quantile(1 - ALPHA / 2, df) + t_quantile(POWER, df)) * error


# --- the stages --------------------------------------------------------------------


def in_universe(events: Iterable[Event], prices: Prices) -> list[Event]:
    """The events whose stock is in the universe the evening before the entry."""

    return [
        event
        for event in events
        if event.entry > 0 and event.instrument_id in prices.members(event.entry - 1)
    ]


def event_counts(events: Sequence[Event], sessions: Sequence[date]) -> dict[str, Any]:
    """No price in it: sizes, days and maturity."""

    out: dict[str, Any] = {
        "events": len(events),
        **dict(Counter(event.direction for event in events)),
    }
    for hold in HORIZONS:
        days: dict[int, Counter] = defaultdict(Counter)
        for event in events:
            if event.entry - 1 + hold <= len(sessions) - 1:
                days[event.entry][event.direction] += 1
        both = [day for day in days.values() if len(day) == 2]
        out[str(hold)] = {
            "mature": sum(sum(day.values()) for day in days.values()),
            "entry_days": len(days),
            "days_with_both": len(both),
            "windows": len(both) // hold,
            "median_positive": statistics.median(d[POSITIVE] for d in both)
            if both
            else None,
            "median_negative": statistics.median(d[NEGATIVE] for d in both)
            if both
            else None,
        }
    return out


def power(events: Sequence[Event], prices: Prices) -> dict[str, Any]:
    """The noise of the same daily series on earlier, unrelated sessions."""

    first = min(event.entry for event in events)
    last = max(event.entry for event in events)
    sessions = prices.panel.sessions
    # a shifted window ends before the first entry, and its T has 20 bars
    low = last - first + max(HORIZONS)
    high = first - 1 - lib.LIQUIDITY_WINDOW
    shifts = list(range(low, high + 1, SHIFT_STEP))
    out: dict[str, Any] = {"shifts": len(shifts), "smallest_shift": low}
    if not shifts:
        return out
    out["from"] = sessions[first - 1 - shifts[-1]]
    out["to"] = sessions[last - 1 - low + max(HORIZONS)]
    for hold in HORIZONS:
        # the days this horizon has: a pending event has no noise either
        mature = [e for e in events if e.entry - 1 + hold <= len(sessions) - 1]
        errors, means, days = [], [], []
        for shift in shifts:
            shifted = [
                event
                for event in mature
                if event.instrument_id in prices.members(event.entry - 1 - shift)
            ]
            values = list(
                spreads(by_day(measure_events(shifted, prices, hold, shift))).values()
            )
            if len(values) < 2:
                continue
            errors.append(statistics.stdev(values) / math.sqrt(len(values) / hold))
            means.append(statistics.fmean(values))
            days.append(len(values))
        block: dict[str, Any] = {"shifts": len(errors)}
        if len(errors) >= 2:
            windows = int(statistics.median(days)) // hold
            error = max(statistics.median(errors), statistics.stdev(means))
            block.update(
                median_days=statistics.median(days),
                windows=windows,
                error_of_days=statistics.median(errors),
                error_of_means=statistics.stdev(means),
            )
            if windows >= 2:
                block["detectable"] = detectable(error, windows)
        out[str(hold)] = block
    return out


def group_block(events: Sequence[Event], prices: Prices) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for hold in HORIZONS:
        rows = measure_events(events, prices, hold)
        days = by_day(rows)
        gross = by_day(rows, "gross")
        spread = series_block(list(spreads(days).values()), hold)
        block: dict[str, Any] = {
            "status": dict(sorted(Counter(row.status for row in rows).items())),
            "spread": spread,
        }
        if "mean" in spread:
            # long one side, short the other: two round trips
            block["spread_after_cost"] = spread["mean"] - 2 * COST
        for side in SIGNS:
            values = [statistics.fmean(d[side]) for d in days.values() if d[side]]
            own = [statistics.fmean(d[side]) for d in gross.values() if d[side]]
            block[side] = {
                "events": sum(len(day[side]) for day in days.values()),
                **series_block(values, hold),
            }
            if own:
                block[side]["excess_after_cost"] = statistics.fmean(values) - COST
                block[side]["return_after_cost"] = statistics.fmean(own) - COST
        out[str(hold)] = block
    return out


def move_bin(value: float | None, limit: float) -> str | None:
    if value is None:
        return None
    return "down" if value <= -limit else "up" if value >= limit else "flat"


def groups(
    calls: Sequence[Call], panel: lib.Panel, prices: Prices
) -> tuple[dict[str, tuple[str, list[Event]]], dict[str, dict[str, int]]]:
    """{key: (label, events)} of the plan, the main one first, and what each
    left out.  A group of other calls is merged again from those calls only."""

    tokens = token_ids(panel)
    first = first_calls(calls)
    out: dict[str, tuple[str, list[Event]]] = {}
    left: dict[str, dict[str, int]] = {}

    def add(key, label, chosen, stocks=lambda call: call.rule | call.ai, liquid=True):
        events, counts = build_events(chosen, panel, tokens, stocks)
        if liquid:
            kept = in_universe(events, prices)
            counts["not_in_universe"] = len(events) - len(kept)
            events = kept
        left[key] = counts
        out[key] = (label, events)

    add("main", "主看：全部", first)
    add("media", "媒體新聞", [c for c in first if not c.official])
    add("official", "官方公告", [c for c in first if c.official])
    for version in sorted({call.version for call in calls}):
        add(version, f"提示 {version}", [c for c in calls if c.version == version])
    add("rule", "只用評分的連結（symbols_json）", first, lambda call: call.rule)
    add("ai", "只用 AI 指名的股票", first, lambda call: call.ai)
    single = [c for c in first if len({t.split(":")[-1] for t in c.rule | c.ai}) == 1]
    add("single", "只談一檔的新聞", single)
    add("any_volume", "不限流動性", first, liquid=False)
    main = out["main"][1]
    names = {"down": "已跌", "flat": "之間", "up": "已漲"}
    for back, limit in MOVES.items():
        binned = defaultdict(list)
        for event in main:
            value = prices.excess_move(event.instrument_id, event.entry - 1, back)
            binned[move_bin(value, limit)].append(event)
        for name, text in names.items():
            label = f"進場前 {back} 日{text}（±{limit * 100:g}%）"
            out[f"move{back}_{name}"] = (label, binned[name])
        left[f"move{back}"] = {"no_price": len(binned[None])}
    return out, left


def tradable(events: Iterable[Event], prices: Prices) -> list[Event]:
    return [
        event
        for event in events
        if not prices.locked(event.instrument_id, event.entry - 1)
    ]


def before_entry(events: Sequence[Event], prices: Prices) -> dict[str, Any]:
    """The day-averaged excess move already behind the events at the entry."""

    out: dict[str, Any] = {}
    for name, read in (
        ("prior_1", lambda i, t: prices.excess_move(i, t, 1)),
        ("prior_5", lambda i, t: prices.excess_move(i, t, 5)),
        ("gap", prices.excess_gap),
    ):
        out[name] = {}
        for side in SIGNS:
            days: dict[int, list[float]] = defaultdict(list)
            for event in events:
                if event.direction != side:
                    continue
                value = read(event.instrument_id, event.entry - 1)
                if value is not None:
                    days[event.entry].append(value)
            means = [statistics.fmean(values) for values in days.values()]
            out[name][side] = statistics.fmean(means) if means else None
    return out


def repeats(events: Sequence[Event], hold: int = 5) -> int:
    """Events of a stock and direction with an earlier one inside ``hold``."""

    seen: dict[tuple[int, str], int] = {}
    count = 0
    for event in events:  # by entry
        key = (event.instrument_id, event.direction)
        if key in seen and event.entry - seen[key] < hold:
            count += 1
        seen[key] = event.entry
    return count


def plan_problem(plan: Path | None, sha256: str | None) -> str | None:
    if plan is None or sha256 is None:
        return "--stage measure needs --plan and its published --plan-sha256"
    if not plan.is_file():
        return f"{plan} does not exist"
    found = hashlib.sha256(plan.read_bytes()).hexdigest()
    if found != sha256:
        return f"{plan} is {found}, not the published {sha256}"
    return None


def run(
    db: Path,
    out: Path,
    stage: str,
    plan_sha256: str | None = None,
    progress: Callable[[str], None] = lambda text: None,
) -> dict[str, Any]:
    started = time.monotonic()
    out.mkdir(parents=True, exist_ok=True)
    con = lib.connect_read_only(db)
    try:
        calls, read = read_calls(con)
    finally:
        con.close()
    if not calls:
        raise SystemExit("no directional call with a stock in this copy")
    first_day = min(call.run_at for call in calls).date()
    market = pr.load_market(
        db, first_day - timedelta(days=LOAD_DAYS), out / "raw", capital_reduction=True
    )
    panel = market.panel
    prices = Prices(market)
    progress(f"panel: {time.monotonic() - started:.1f}s")
    grouped, left = groups(calls, panel, prices)
    result: dict[str, Any] = {
        "tool": TOOL,
        "version": VERSION,
        "issue": ISSUE,
        "stage": stage,
        "plan_sha256": plan_sha256,
        "latest_session": panel.sessions[-1],
        "calls": {**read, "first_of_item": len(first_calls(calls))},
        "first_run_at": min(call.run_at for call in calls),
        "last_run_at": max(call.run_at for call in calls),
        "left_out": left,
        "counts": {
            key: {"label": label, **event_counts(events, panel.sessions)}
            for key, (label, events) in grouped.items()
        },
        "repeats_in_5": repeats(grouped["main"][1]),
    }
    main = grouped["main"][1]
    if stage == "power":
        result["power"] = {
            key: power(grouped[key][1], prices)
            for key in ("main", "media", "official")
            if grouped[key][1]
        }
    else:
        free = tradable(main, prices)
        grouped["tradable"] = ("扣掉進場日整天鎖漲跌停", free)
        result["locked"] = len(main) - len(free)
        result["groups"] = {
            key: {"label": label, **group_block(events, prices)}
            for key, (label, events) in grouped.items()
        }
        result["before_entry"] = before_entry(main, prices)
        result["conclusion"] = conclude(
            {hold: result["groups"]["main"][str(hold)]["spread"] for hold in HORIZONS}
        )
        write_events(out / "events.csv", main, prices)
    (out / "tables.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    (out / "summary.md").write_text(markdown(result), encoding="utf-8")
    timings = {
        "elapsed_seconds": round(time.monotonic() - started, 1),
        "peak_memory_gb": lib._load("backtest_research").peak_memory_gb(),
    }
    (out / "timings.json").write_text(json.dumps(timings) + "\n", encoding="utf-8")
    return {**result, **timings}


def write_events(path: Path, events: Sequence[Event], prices: Prices) -> None:
    """Each main event; an empty cell is a missing price or a pending window."""

    panel = prices.panel
    by_hold = {hold: measure_events(events, prices, hold) for hold in HORIZONS}
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            ["entry_date", "exchange", "symbol", "direction", "items", "prior_1"]
            + ["prior_5", "gap"]
            + [f"{name}_{hold}" for hold in HORIZONS for name in ("status", "excess")]
        )
        for k, event in enumerate(events):
            i, t = event.instrument_id, event.entry - 1
            pending = event.entry >= len(panel.sessions)
            cells = [
                prices.excess_move(i, t, 1),
                prices.excess_move(i, t, 5),
                prices.excess_gap(i, t),
            ]
            for hold in HORIZONS:
                cells += [by_hold[hold][k].status, by_hold[hold][k].value]
            writer.writerow(
                [
                    "" if pending else panel.sessions[event.entry],
                    *panel.symbols[i][:2],
                    event.direction,
                    event.items,
                    *(f"{c:.6f}" if isinstance(c, float) else c or "" for c in cells),
                ]
            )


# --- the report ------------------------------------------------------------------------


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:+.2f}%"


def _num(value: float | None) -> str:
    return "—" if value is None else f"{value:.2f}"


def markdown(result: Mapping[str, Any]) -> str:
    lines = [
        f"# 新聞 AI 方向與之後的超額報酬（{TOOL} v{VERSION}，{result['stage']}）",
        "",
        "只列不判；一個樣本是一個進場日，不是一則新聞。",
        "",
        f"- 資料日：{result['latest_session']}；判讀 {result['first_run_at']}～"
        f"{result['last_run_at']}（UTC）",
        f"- 計畫檔 SHA-256：{result['plan_sha256'] or '（尚未寫定）'}",
        f"- 判讀：{json.dumps(result['calls'], ensure_ascii=False)}",
        f"- 主看的事件裡，5 日內同一檔同方向重複：{result['repeats_in_5']}",
        "",
        "## 事件數",
        "",
        "| 組 | 事件 | 利多 | 利空 | 兩邊都有的進場日 1／5／20 | 不重疊窗 1／5／20 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for row in result["counts"].values():
        both = "／".join(str(row[str(h)]["days_with_both"]) for h in HORIZONS)
        windows = "／".join(str(row[str(h)]["windows"]) for h in HORIZONS)
        lines.append(
            f"| {row['label']} | {row['events']} | {row.get(POSITIVE, 0)} | "
            f"{row.get(NEGATIVE, 0)} | {both} | {windows} |"
        )
    lines += ["", "沒算進去的：", ""]
    lines += [
        f"- {key}：{json.dumps(counts, ensure_ascii=False)}"
        for key, counts in result["left_out"].items()
    ]
    if "power" in result:
        lines += [
            "",
            "## 抓得到多大的差距",
            "",
            f"雙尾 {ALPHA:g}、檢定力 {POWER:g}；雜訊取自同一批股票與方向往前平移的日子。",
            "",
            "| 組 | 持有 | 平移次數 | 窗 | 標準誤（逐日） | 標準誤（平移間） | 抓得到 |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
        for key, block in result["power"].items():
            for hold in HORIZONS:
                row = block.get(str(hold), {})
                lines.append(
                    f"| {result['counts'][key]['label']} | {hold} | "
                    f"{row.get('shifts', 0)} | {row.get('windows', '—')} | "
                    f"{_pct(row.get('error_of_days'))} | "
                    f"{_pct(row.get('error_of_means'))} | "
                    f"{_pct(row.get('detectable'))} |"
                )
    if "groups" in result:
        lines += ["", f"## 結論：{result['conclusion']}", ""]
        for hold in HORIZONS:
            note = "" if hold in JUDGED else "（只列，不下結論）"
            lines += [
                f"### 第 {hold} 個交易日收盤{note}",
                "",
                "| 組 | 利多減利空 | t（門檻） | 區間 | 進場日／窗 | 扣兩邊成本 | "
                "利多減母體（t） | 利空減母體（t） | 利多自己扣成本 | 狀態 |",
                "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
            ]
            for row in result["groups"].values():
                block = row[str(hold)]
                s, p, n = block["spread"], block[POSITIVE], block[NEGATIVE]
                lines.append(
                    f"| {row['label']} | {_pct(s.get('mean'))} | {_num(s.get('t'))}"
                    f"（{_num(s.get('critical'))}） | {_pct(s.get('low'))}～"
                    f"{_pct(s.get('high'))} | {s['days']}／{s['windows']} | "
                    f"{_pct(block.get('spread_after_cost'))} | "
                    f"{_pct(p.get('mean'))}（{_num(p.get('t'))}） | "
                    f"{_pct(n.get('mean'))}（{_num(n.get('t'))}） | "
                    f"{_pct(p.get('return_after_cost'))} | "
                    f"{json.dumps(block['status'], ensure_ascii=False)} |"
                )
            lines.append("")
        lines += [
            "## 進場前已經走了多少（減母體，依進場日平均）",
            "",
            "| | 利多 | 利空 |",
            "| --- | --- | --- |",
        ]
        for name, label in (
            ("prior_1", "進場前 1 日"),
            ("prior_5", "進場前 5 日"),
            ("gap", "進場日開盤跳空"),
        ):
            row = result["before_entry"][name]
            lines.append(f"| {label} | {_pct(row[POSITIVE])} | {_pct(row[NEGATIVE])} |")
        lines += ["", f"進場日整天鎖漲跌停的事件：{result['locked']}"]
    return "\n".join(lines) + "\n"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=f"{TOOL}.py",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--db", required=True, help="a copy_db.py production copy")
    parser.add_argument("--out", required=True)
    parser.add_argument("--stage", required=True, choices=("power", "measure"))
    parser.add_argument("--plan", type=Path, help="the plan file (measure)")
    parser.add_argument("--plan-sha256", help="its SHA-256 as published (measure)")
    parser.add_argument("--min-free-gb", type=float, default=bb.MIN_FREE_GB)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    db = Path(args.db)
    problems = sp.refusals(db, args.min_free_gb)
    if args.stage == "measure":
        problem = plan_problem(args.plan, args.plan_sha256)
        problems += [problem] if problem else []
    if problems:
        print(json.dumps({"refused": problems}, ensure_ascii=False))
        return 2
    result = run(
        db,
        Path(args.out),
        args.stage,
        args.plan_sha256 if args.stage == "measure" else None,
        progress=lambda text: print(text, file=sys.stderr, flush=True),
    )
    print(
        json.dumps(
            {
                "out": str(Path(args.out).resolve()),
                "elapsed_seconds": result["elapsed_seconds"],
                "peak_memory_gb": result["peak_memory_gb"],
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
