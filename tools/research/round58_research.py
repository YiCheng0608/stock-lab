"""Round 58 of the new-strategy exploration: the short pool compared, BX1～BX4 (#1606).

docs/spec/evidence.md 第五十八輪：BX1～BX4 (#1606 decision 7832184497): the
four were registered in the same PR as this tool, before anyone ran it on
the research DB.  Nothing here is a command-line option: a change of a
definition is a new code.

The control ``S0`` is #1604's rebuilt short pool (``backtest_baseline``): the
5,000-lot universe, the product's ``volume_up``, ``breakout20`` and
``chips_top20`` through ``backtest_baseline.short_entries`` (the function
``rebuild_day`` itself calls), its top 5 bought at T+1's open.  Each group
changes one thing of it, every T after its close, with T's data and before:

- BX1: the universe is every stock／ipo whose official turnover
  (``turnover_status = available``) is there on each of the 20 sessions to T
  and averages ≥ 200,000,000 NT$; one day without it leaves the stock out.
- BX2: S0's universe plus the stocks of 1,000 to under 5,000 lots (the
  20-session mean, ``backtest_baseline.liquid_of``) whose mean amplitude
  ``(high − low) ÷ previous close`` over the 20 sessions to T is ≥ 4 %
  (adjusted prices; a missing value on any of the 20, or the 21st close
  before them, leaves it out).
- BX3: S0's pool, its top 5 ordered by the group's momentum: the mean of the
  members' 5-session return (T's close over the close 5 sessions before,
  adjusted), over the members with a bar on both and a 20-session mean of at
  least 1,000 lots; fewer than 3 such members leave the group without a
  value.
- BX4: S0's pool, its top 5 ordered by the group's turnover concentration:
  the group's share of the whole market's official turnover over the last 5
  sessions to T, over its share in the 60 sessions before them; fewer than 3
  members with a bar on T, or a zero share or total, leave no value.

The groups are the official industries of the #779 member table
(``mainstream_research``: its sha256, ``group_members`` under the AC-1
decision, the latest snapshot on or before T).  BX3 and BX4 sort S0's
selected entries by their group's value, high first; ties and the entries
without a value (last) keep the product's order; a stock in two groups takes
the higher value.

Every group and the control are traded by ``portfolio_research.simulate``
(K accounts, costs, limit locks, delayed sales; the delisted and transferred
held at their last close as #1604) for K = 1, 3, 5; K = 5 is judged by
``explore_research.explore_judge`` on the daily excess over S0's top 5 (t ≥ 2
on the exploration, the fixed Bonferroni t ≥ 3.491 for 104 on the
validation) and the mean daily return > 0.  Listed only: K = 1 and 3, the
excess over S0's whole pool, the population (``evidence_lib.universe``,
1,000 lots, the same engine) and TAIEX, trades, rolling 60／120-session
windows and the regimes (``backtest_baseline``).  The gate and the ledgers
are ``explore_research``'s.
"""

from __future__ import annotations

import argparse
import bisect
import csv
import gc
import hashlib
import json
import statistics
import sys
import time
from array import array
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backtest_baseline as bt  # noqa: E402
import evidence_lib as lib  # noqa: E402
import exit_research as er  # noqa: E402
import explore_research as ex  # noqa: E402
import mainstream_research as ms  # noqa: E402
import portfolio_research as pr  # noqa: E402

VERSION = 1
DESIGN = "1606"
TOOL = "round58_research"
# Registered and written in one PR (#1606 decision 7832184497 第 5 點): the
# registration commit is that PR's merge commit.
REGISTRATION = "#1606 的 PR 的 merge commit（登記段與工具同一個 PR）"
DECISION = (
    "https://github.com/YiCheng0608/stock-lab/issues/1606#issuecomment-7832184497"
)

EXPLORATION, VALIDATION, USED = ex.EXPLORATION, ex.VALIDATION, ex.USED
STAGES = ex.STAGES
MIN_SEGMENT_DAYS = dict(ex.MIN_SEGMENT_DAYS)
MIN_T = ex.MIN_T
VALIDATION_MIN_T = 3.491  # one-sided 0.025 ÷ 104
ROUND = 58
ROUND_SIZE = 4
CUMULATIVE = 104  # 100 to round 57 (BW1) and BX1～BX4; H1 apart

# The list dates: #1604's first (both markets' chips on 5 days) to each
# segment's end; the later segments from their first session.
SEGMENTS: dict[str, tuple[date, date]] = {
    EXPLORATION: (bt.FIRST_T, ex.SEGMENTS[EXPLORATION][1]),
    VALIDATION: ex.SEGMENTS[VALIDATION],
    USED: ex.SEGMENTS[USED],
}
LOAD_DAYS = bt.LOAD_DAYS  # calendar days before a segment's first list date

CONTROL = "S0"
POOL = "S0_pool"  # S0's whole selected pool, listed only
POPULATION = pr.POPULATION
TAIEX = pr.TAIEX
TOP = bt.TOP
HOLDS = (1, 3, 5)
MAIN_HOLD = 5
MIN_LOTS = lib.DEFAULT_MIN_LOTS  # the population's, and the liquid floor

TURNOVER_AVAILABLE = ex.TURNOVER_AVAILABLE
TURNOVER_DAYS = 20
MIN_TURNOVER = 200_000_000.0
SUPPLEMENT_LOTS = (1000.0, 5000.0)  # [low, high)
AMPLITUDE_DAYS = 20
# evidence.md 開頭「還原」 (#1343): the panel is #1604's, with the capital
# reductions (#1627 review 6)
CAPITAL_REDUCTION = True
ADJUST_RULE = (
    "the panel of backtest_baseline, read by portfolio_research.load_market "
    "with capital_reduction=CAPITAL_REDUCTION from the segment's first list "
    "date less LOAD_DAYS to the segment's end; the volumes are the stored ones"
)
MIN_AMPLITUDE = 0.04
# The mean amplitude is rounded before the 4% test: 20 float additions of an
# exact 4% must not fall a hair under it (#1627 review 4).
AMPLITUDE_DIGITS = 10
MOMENTUM_SESSIONS = 5
MOMENTUM_MIN_LOTS = 1000.0
MIN_GROUP_MEMBERS = 3
CONCENTRATION_RECENT = 5
CONCENTRATION_PRIOR = 60

HYPOTHESES: dict[str, dict[str, Any]] = {
    "BX1": {
        "label": "成交額門檻",
        "change": "universe",
        "universe": ["turnover_mean", TURNOVER_DAYS, MIN_TURNOVER],
    },
    "BX2": {
        "label": "價差補充池",
        "change": "universe",
        "universe": [
            "s0_plus_amplitude",
            list(SUPPLEMENT_LOTS),
            AMPLITUDE_DAYS,
            MIN_AMPLITUDE,
        ],
    },
    "BX3": {
        "label": "族群動能",
        "change": "order",
        "order": [
            "group_momentum",
            MOMENTUM_SESSIONS,
            MOMENTUM_MIN_LOTS,
            MIN_GROUP_MEMBERS,
        ],
    },
    "BX4": {
        "label": "族群集中度",
        "change": "order",
        "order": [
            "group_concentration",
            CONCENTRATION_RECENT,
            CONCENTRATION_PRIOR,
            MIN_GROUP_MEMBERS,
        ],
    },
}
NAMES = {
    CONTROL: "S0 現行 5,000 張（對照）",
    POOL: "S0 同池全部（只列出）",
    POPULATION: "母體（只列出）",
    TAIEX: "加權指數（只列出）",
    **{name: f"{name} {spec['label']}" for name, spec in HYPOTHESES.items()},
}
TOP_KEYS = (CONTROL, *HYPOTHESES)
ALL_KEYS = (*TOP_KEYS, POOL, POPULATION)
VOLATILE_KEYS = ex.VOLATILE_KEYS


def _exclusions_sha256() -> str:
    path = lib.research_report().EXCLUSIONS_PATH
    return hashlib.sha256(path.read_bytes()).hexdigest()


def definitions() -> dict[str, Any]:
    from app import candidate_pool as cp
    from app import short_pool as sp

    return {
        "version": VERSION,
        "hypotheses": HYPOTHESES,
        "control": [CONTROL, bt.VERSION, bt.SHORT_KEPT],
        "short_config": sp.DEFAULT_SHORT_CONFIG.as_json(),
        # the 1,000-lot liquid set, the features and the history (#1627 review 3)
        "candidate_config": cp.DEFAULT_CONFIG.as_json(),
        "amplitude_digits": AMPLITUDE_DIGITS,
        "segments": SEGMENTS,
        "load_days": LOAD_DAYS,
        "min_segment_days": MIN_SEGMENT_DAYS,
        "min_t": [MIN_T, VALIDATION_MIN_T],
        "round": [ROUND, ROUND_SIZE, CUMULATIVE],
        "costs": [pr.SLIPPAGE, pr.FEE, pr.TAX],
        "top": TOP,
        "holds": [HOLDS, MAIN_HOLD],
        "min_lots": MIN_LOTS,
        "turnover": TURNOVER_AVAILABLE,
        "members": [ms.MEMBERS_SHA256, ms.SOURCE_EXCHANGES, ms.RETROACTIVE],
        "theme_table_date": bt.THEME_TABLE_DATE,
        # the daily limit of tradable_picks and exit_quote, by the bar's date
        # (exit_research.daily_limit, #922; #1627 review 6)
        "limit": [
            str(er.LIMIT_BEFORE_WIDENING),
            str(er.LIMIT_WIDENED_ON),
            str(er.LIMIT),
        ],
        # evidence.md 開頭「還原」
        "adjust": {
            "capital_reduction": CAPITAL_REDUCTION,
            "rule": ADJUST_RULE,
            "factor": pr.REDUCTION_RULE,
            "table": pr.REDUCTION_TABLE,
            "reasons": list(pr.REDUCTION_REASONS),
            "fields": [list(names) for names in pr.REDUCTION_FIELDS],
        },
        # the bars load_market leaves out (bar_exclusions.json)
        "exclusions": _exclusions_sha256(),
        # listed only, but numbers: the rolling windows (#1627 review 1)
        "rolling": [bt.WINDOWS, bt.STEP, bt.TAIL],
    }


def definitions_sha256() -> str:
    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- loading ---------------------------------------------------------------------


@dataclass
class Inputs:
    """What a segment reads: the panel (``load_market`` with the capital
    reductions, as #1604), the official turnovers, the member table and the
    statuses."""

    market: Any
    members: Any  # mainstream_research.Context
    statuses: dict[int, str]
    turnover: dict[int, array] = field(default_factory=dict)
    # cumulative turnover over each instrument's own bars (a missing one 0)
    cumulative: dict[int, array] = field(default_factory=dict)
    # the whole market's cumulative turnover over the panel's sessions
    market_cumulative: array = field(default_factory=lambda: array("d"))
    # the same running counts of the bars without a turnover (listed only)
    missing_cumulative: dict[int, array] = field(default_factory=dict)
    market_missing_cumulative: array = field(default_factory=lambda: array("d"))
    taiex_days: list[date] = field(default_factory=list)

    @property
    def panel(self) -> lib.Panel:
        return self.market.panel


def load_turnover(db: Path, inputs: Inputs, start: date, end: date) -> None:
    """``explore_research.load_context``'s turnover read on this panel: a bar
    whose ``turnover_status`` is not ``available`` (or null) has none."""

    series = inputs.panel.series
    for instrument_id, item in series.items():
        inputs.turnover[instrument_id] = array("d", [lib.NAN]) * len(item.dates)
    types = lib.research_report().BENCHMARK_TYPES
    con = lib.connect_read_only(db)
    try:
        for instrument_id, day, turnover, status in con.execute(
            "select mb.instrument_id, mb.trading_date, mb.turnover, mb.turnover_status "
            "from market_bars mb join instruments i on i.id = mb.instrument_id "
            f"where i.instrument_type in ({','.join('?' * len(types))}) "
            "and mb.trading_date >= ? and mb.trading_date <= ?",
            (*types, start.isoformat(), end.isoformat()),
        ):
            item = series.get(instrument_id)
            at = None if item is None else item.position.get(date.fromisoformat(day))
            if at is None or status != TURNOVER_AVAILABLE or turnover is None:
                continue
            inputs.turnover[instrument_id][at] = float(turnover)
    finally:
        con.close()
    accumulate(inputs)


def accumulate(inputs: Inputs) -> None:
    """The running sums ``group_concentration`` reads: per instrument over its
    own bars, and the whole market's over the panel's sessions.  A sum adds
    the bars with a usable turnover only; the ones without are left out (and
    counted apart, listed only)."""

    series = inputs.panel.series
    index = {day: k for k, day in enumerate(inputs.panel.sessions)}
    daily = [0.0] * len(inputs.panel.sessions)
    gaps = [0.0] * len(inputs.panel.sessions)
    for instrument_id, values in inputs.turnover.items():
        item = series[instrument_id]
        running, holes = array("d", [0.0]), array("d", [0.0])
        total = missing = 0.0
        for at, value in enumerate(values):
            if value == value:
                total += value
                daily[index[item.dates[at]]] += value
            else:
                missing += 1
                gaps[index[item.dates[at]]] += 1
            running.append(total)
            holes.append(missing)
        inputs.cumulative[instrument_id] = running
        inputs.missing_cumulative[instrument_id] = holes

    def prefix(values):
        out, total = array("d", [0.0]), 0.0
        for value in values:
            total += value
            out.append(total)
        return out

    inputs.market_cumulative = prefix(daily)
    inputs.market_missing_cumulative = prefix(gaps)


def load(db: Path, members: Path, start: date, end: date, raw_dir: Path) -> Inputs:
    """The panel from ``start`` to ``end``, nothing after ``end`` read."""

    market = pr.load_market(
        db, start, raw_dir, end=end, capital_reduction=CAPITAL_REDUCTION
    )
    con = lib.connect_read_only(db)
    try:
        statuses = dict(con.execute("select id, status from instruments"))
    finally:
        con.close()
    inputs = Inputs(
        market, ms.build_context(market, ms.read_members(members, end)), statuses
    )
    load_turnover(db, inputs, start, end)
    inputs.taiex_days = [
        d for d in market.panel.sessions if d in market.panel.index_close
    ]
    return inputs


# --- the universes (BX1, BX2) -------------------------------------------------------


def turnover_universe(
    inputs: Inputs, sessions: Sequence[date], day: date
) -> dict[int, float]:
    """BX1: {instrument: mean turnover} of the stocks listed on ``day`` with an
    official turnover on each of the last ``TURNOVER_DAYS`` sessions, mean ≥
    ``MIN_TURNOVER``."""

    window = list(sessions[-TURNOVER_DAYS:])
    out: dict[int, float] = {}
    if len(window) < TURNOVER_DAYS:
        return out
    for instrument_id in inputs.panel.listed.get(day, ()):
        item = inputs.panel.series[instrument_id]
        values = inputs.turnover.get(instrument_id)
        if values is None:
            continue
        total = 0.0
        for d in window:
            at = item.position.get(d)
            if at is None:
                break
            value = values[at]
            if value != value:
                break
            total += value
        else:
            mean = total / TURNOVER_DAYS
            if mean >= MIN_TURNOVER:
                out[instrument_id] = mean
    return out


def mean_amplitude(item: lib.Series, sessions: Sequence[date]) -> float | None:
    """The mean of ``(high − low) ÷ previous close`` over the last
    ``AMPLITUDE_DAYS`` sessions; the previous close is the stock's bar of the
    session before (missing or ≤ 0 on any: None)."""

    window = list(sessions[-(AMPLITUDE_DAYS + 1) :])
    if len(window) < AMPLITUDE_DAYS + 1:
        return None
    total = 0.0
    previous = None
    for k, d in enumerate(window):
        at = item.position.get(d)
        if at is None:
            return None
        close = item.close[at]
        if k > 0:
            high, low = item.high[at], item.low[at]
            if not (high == high and low == low and previous and previous > 0):
                return None
            if high <= 0 or low <= 0:
                return None
            total += (high - low) / previous
        previous = close if close == close and close > 0 else None
    return total / AMPLITUDE_DAYS


def amplitude_universe(
    inputs: Inputs,
    sessions: Sequence[date],
    liquid: Mapping[int, float],
    s0: Mapping[int, float],
) -> tuple[dict[int, float], set[int]]:
    """BX2: S0's universe plus the supplement; (universe, the supplement)."""

    low, high = SUPPLEMENT_LOTS
    supplement = set()
    for instrument_id, lots in liquid.items():
        if not (low <= lots < high):
            continue
        value = mean_amplitude(inputs.panel.series[instrument_id], sessions)
        if value is not None and round(value, AMPLITUDE_DIGITS) >= MIN_AMPLITUDE:
            supplement.add(instrument_id)
    universe = dict(s0)
    for instrument_id in supplement:
        universe[instrument_id] = liquid[instrument_id]
    return universe, supplement


# --- the group values (BX3, BX4) -------------------------------------------------------


def group_momentum(
    inputs: Inputs,
    members: Sequence[int],
    sessions: Sequence[date],
    liquid: Mapping[int, float],
) -> float | None:
    """The mean 5-session return of the members with ≥ 1,000 lots (``liquid``)
    and a close on T and 5 sessions before; fewer than 3: None."""

    if len(sessions) < MOMENTUM_SESSIONS + 1:
        return None
    now, then = sessions[-1], sessions[-1 - MOMENTUM_SESSIONS]
    values = []
    for instrument_id in members:
        if liquid.get(instrument_id, 0.0) < MOMENTUM_MIN_LOTS:
            continue
        item = inputs.panel.series[instrument_id]
        a, b = item.position.get(then), item.position.get(now)
        if a is None or b is None:
            continue
        before, after = item.close[a], item.close[b]
        if not (before == before and after == after and before > 0 and after > 0):
            continue
        values.append(after / before - 1.0)
    if len(values) < MIN_GROUP_MEMBERS:
        return None
    return statistics.fmean(values)


def _sum_between(inputs: Inputs, instrument_id: int, first: date, last: date) -> float:
    item = inputs.panel.series[instrument_id]
    running = inputs.cumulative.get(instrument_id)
    if running is None:
        return 0.0
    a = bisect.bisect_left(item.dates, first)
    b = bisect.bisect_right(item.dates, last)
    return running[b] - running[a]


def concentration_gaps(
    inputs: Inputs, members: Sequence[int], at: int
) -> tuple[int, int]:
    """(the members' bars, those without a turnover) in BX4's 65 sessions to
    ``panel.sessions[at]``; listed only."""

    sessions = inputs.panel.sessions
    start = max(0, at - CONCENTRATION_RECENT - CONCENTRATION_PRIOR + 1)
    bars = missing = 0
    for instrument_id in members:
        item = inputs.panel.series[instrument_id]
        holes = inputs.missing_cumulative.get(instrument_id)
        a = bisect.bisect_left(item.dates, sessions[start])
        b = bisect.bisect_right(item.dates, sessions[at])
        bars += b - a
        if holes is not None:
            missing += int(holes[b] - holes[a])
    return bars, missing


def group_concentration(
    inputs: Inputs, members: Sequence[int], at: int
) -> float | None:
    """The group's share of the market's turnover over the 5 sessions to
    ``panel.sessions[at]`` over its share in the 60 before them; fewer than 3
    members, a short history or a zero share or total: None."""

    sessions = inputs.panel.sessions
    if len(members) < MIN_GROUP_MEMBERS:
        return None
    start = at - CONCENTRATION_RECENT - CONCENTRATION_PRIOR + 1
    if start < 0:
        return None
    split = at - CONCENTRATION_RECENT + 1
    market = inputs.market_cumulative
    recent_total = market[at + 1] - market[split]
    prior_total = market[split] - market[start]
    if recent_total <= 0 or prior_total <= 0:
        return None
    recent = prior = 0.0
    for instrument_id in members:
        recent += _sum_between(inputs, instrument_id, sessions[split], sessions[at])
        prior += _sum_between(
            inputs, instrument_id, sessions[start], sessions[split - 1]
        )
    if recent <= 0 or prior <= 0:
        return None
    return (recent / recent_total) / (prior / prior_total)


def reorder(entries: Sequence[int], values: Mapping[int, float | None]) -> list[int]:
    """``entries`` (the product's order) by value, high first; the ones
    without a value last; ties keep the order."""

    def key(item):
        k, instrument_id = item
        value = values.get(instrument_id)
        return (0, -value, k) if value is not None else (1, 0.0, k)

    return [i for _, i in sorted(enumerate(entries), key=key)]


# --- one list date ------------------------------------------------------------------------


@dataclass
class DayPicks:
    day: date
    position: int  # in panel.sessions
    regime: str
    picks: dict[str, list[int]]  # key -> the ordered names (S0_pool: all)
    sources: dict[str, dict[int, tuple[str, ...]]]
    sizes: dict[str, int]
    supplement: set[int] = field(default_factory=set)
    missing: dict[str, int] = field(
        default_factory=dict
    )  # BX3, BX4 entries without a value
    # BX4's window: the members' bars, those without a turnover, and the
    # market's bars without one (listed only)
    gaps: dict[str, int] = field(default_factory=dict)


def selected(entries) -> list[int]:
    return [entry.instrument_id for entry in entries if entry.selected]


def _sources(entries) -> dict[int, tuple[str, ...]]:
    return {
        entry.instrument_id: tuple(sorted(entry.hits))
        for entry in entries
        if entry.selected
    }


def rebuild(inputs: Inputs, at: int, db=None, population: bool = True) -> DayPicks:
    """Every group's names on ``inputs.taiex_days[at]``."""

    from app import candidate_pool as cp
    from app import short_pool as sp

    panel = inputs.panel
    config = cp.DEFAULT_CONFIG
    short_config = sp.DEFAULT_SHORT_CONFIG
    taiex_days = inputs.taiex_days
    day = taiex_days[at]
    sessions = bt.window_sessions(taiex_days, at, config.history_sessions)
    index_close = [panel.index_close[d] for d in sessions]
    liquid = bt.liquid_of(
        panel, sessions, config.liquidity_days, config.min_average_lots
    )
    s0 = {k: v for k, v in liquid.items() if v >= short_config.min_average_lots}
    bx1 = turnover_universe(inputs, sessions, day)
    bx2, supplement = amplitude_universe(inputs, sessions, liquid, s0)
    need = set(liquid) | set(bx1)
    bars = {iid: bt.bars_of(panel.series[iid], sessions) for iid in need}
    features = {
        iid: cp.stock_features(item, index_close, config) for iid, item in bars.items()
    }
    known = db is not None and day >= bt.THEME_TABLE_DATE
    themes = cp.theme_memberships(db, day) if known else {}

    def pool(universe):
        return bt.short_entries(
            panel,
            day,
            sessions,
            index_close,
            universe,
            features,
            bars,
            themes,
            short_config,
        )

    pools = {CONTROL: pool(s0), "BX1": pool(bx1), "BX2": pool(bx2)}
    base = selected(pools[CONTROL])
    groups, _retro, _remapped = ms.group_members(inputs.members, day)
    of: dict[int, list[str]] = defaultdict(list)
    for group_id, ids in groups.items():
        for instrument_id in ids:
            of[instrument_id].append(group_id)
    s_at = bisect.bisect_left(panel.sessions, day)
    momentum: dict[str, float | None] = {}
    concentration: dict[str, float | None] = {}
    gaps = {"member_bars": 0, "member_missing": 0, "market_missing": 0}
    for instrument_id in base:
        for group_id in of.get(instrument_id, ()):
            if group_id not in momentum:
                members = sorted(groups[group_id])
                momentum[group_id] = group_momentum(inputs, members, sessions, liquid)
                concentration[group_id] = group_concentration(inputs, members, s_at)
                bars_, missing_ = concentration_gaps(inputs, members, s_at)
                gaps["member_bars"] += bars_
                gaps["member_missing"] += missing_
    first = max(0, s_at - CONCENTRATION_RECENT - CONCENTRATION_PRIOR + 1)
    holes = inputs.market_missing_cumulative
    if len(holes) > s_at + 1:
        gaps["market_missing"] = int(holes[s_at + 1] - holes[first])

    def best(table, instrument_id):
        values = [
            table[g] for g in of.get(instrument_id, ()) if table.get(g) is not None
        ]
        return max(values) if values else None

    bx3_values = {i: best(momentum, i) for i in base}
    bx4_values = {i: best(concentration, i) for i in base}
    picks = {
        CONTROL: base,
        POOL: base,
        "BX1": selected(pools["BX1"]),
        "BX2": selected(pools["BX2"]),
        "BX3": reorder(base, bx3_values),
        "BX4": reorder(base, bx4_values),
    }
    if population:
        picks[POPULATION] = [
            item.instrument_id for item, _ in lib.universe(panel, day, MIN_LOTS)
        ]
    closes = [panel.index_close[d] for d in sessions]
    return DayPicks(
        day,
        s_at,
        bt.regime_of(closes),
        picks,
        {key: _sources(pools[key]) for key in pools},
        {
            "liquid": len(liquid),
            CONTROL: len(s0),
            "BX1": len(bx1),
            "BX2": len(bx2),
            "pool_S0": len(base),
            "pool_BX1": len(picks["BX1"]),
            "pool_BX2": len(picks["BX2"]),
        },
        supplement,
        {
            "BX3": sum(1 for v in bx3_values.values() if v is None),
            "BX4": sum(1 for v in bx4_values.values() if v is None),
        },
        gaps,
    )


def list_positions(inputs: Inputs, segment: str) -> list[int]:
    """Indexes in ``taiex_days`` of the segment's list dates: T in the
    segment, 240 sessions behind it, T+1 still in the segment."""

    from app import candidate_pool as cp

    first, last = SEGMENTS[segment]
    sessions = inputs.panel.sessions
    end = bisect.bisect_right(sessions, last) - 1
    position = {d: k for k, d in enumerate(sessions)}
    history = cp.DEFAULT_CONFIG.history_sessions
    out = []
    for at, day in enumerate(inputs.taiex_days):
        if first <= day <= last and at + 1 >= history and position[day] + 1 <= end:
            out.append(at)
    return out


# --- trading the groups -------------------------------------------------------------


def _taiex(panel: lib.Panel, first: int, last: int) -> list[float | None]:
    out = []
    for s in range(first, last + 1):
        now = panel.index_close.get(panel.sessions[s])
        before = panel.index_close.get(panel.sessions[s - 1])
        out.append(now / before - 1.0 if now and before and before > 0 else None)
    return out


def _metrics(mine: Sequence[float], other: Sequence[float | None]) -> dict[str, Any]:
    return pr.excess_metrics([a - b for a, b in zip(mine, other) if b is not None])


def trade_hold(
    inputs: Inputs, days: Sequence[DayPicks], end: int, hold: int, keys: Sequence[str]
) -> dict[str, Any] | None:
    """Every key's curve for one K: the list dates whose K-th session is on or
    before ``end``."""

    panel = inputs.panel
    by_position = {d.position: d for d in days}
    span = bt.variant_span(sorted(by_position), end, hold)
    if span is None:
        return None
    kept, first, last = span
    ended = bt.last_bars(panel, inputs.statuses)
    quote = bt.exit_quote(inputs.market, ended)
    variants: dict[str, bt.Variant] = {}
    for key in keys:
        counts: Counter = Counter()
        picks = bt.tradable_picks(
            {at + 1: list(by_position[at].picks.get(key, [])) for at in kept},
            ended,
            counts,
        )
        simulation = pr.simulate(
            picks, quote, first, last, hold, TOP if key in TOP_KEYS else None
        )
        returns = pr.daily_returns(simulation.equity)
        trades = (
            []
            if key == POPULATION
            else [(p.bought - first, bt.trade_return(p)) for p in simulation.positions]
        )
        variants[key] = bt.Variant(
            CONTROL, hold, key, returns, trades, {**simulation.counts, **counts}
        )
        del simulation, picks
    dates = panel.sessions[first : last + 1]
    regimes_at = bt.regimes_by_day(panel)
    regimes = [
        regimes_at.get(panel.sessions[s - 1], "unknown") for s in range(first, last + 1)
    ]
    return {
        "kept": kept,
        "first": first,
        "last": last,
        "dates": dates,
        "taiex": _taiex(panel, first, last),
        "regimes": regimes,
        "variants": variants,
    }


def benchmarks(
    curves: Mapping[str, Any], key: str
) -> dict[str, Sequence[float | None]]:
    out: dict[str, Sequence[float | None]] = {}
    variants = curves["variants"]
    if key != CONTROL and key in TOP_KEYS:
        out[CONTROL] = variants[CONTROL].returns
    if key in TOP_KEYS and POOL in variants:
        out[POOL] = variants[POOL].returns
    if key != POPULATION and POPULATION in variants:
        out[POPULATION] = variants[POPULATION].returns
    out[TAIEX] = curves["taiex"]
    return out


def summarize_rolling(
    rows: Sequence[Mapping[str, Any]], names: Sequence[str]
) -> dict[str, Any]:
    """``backtest_baseline.summarize_rolling`` over these benchmarks."""

    out = {}
    for width in bt.WINDOWS:
        chosen = [row for row in rows if row["window"] == width]
        entry: dict[str, Any] = {"windows": len(chosen)}
        for name in names:
            values = [
                row[f"vs_{name}"]["excess"]
                for row in chosen
                if row.get(f"vs_{name}", {}).get("days")
            ]
            if values:
                entry[f"vs_{name}"] = {
                    "positive_share": sum(1 for v in values if v > 0) / len(values),
                    "median": statistics.median(values),
                    "min": min(values),
                    "max": max(values),
                }
        out[str(width)] = entry
    return out


def overlap(days: Sequence[DayPicks], key: str) -> dict[str, Any]:
    """Of the key's top 5 names over the list dates, the share also in S0's
    top 5 (and for BX2 the share from the supplement)."""

    names = shared = extra = 0
    for d in days:
        mine = d.picks.get(key, [])[:TOP]
        control = set(d.picks.get(CONTROL, [])[:TOP])
        names += len(mine)
        shared += sum(1 for i in mine if i in control)
        extra += sum(1 for i in mine if i in d.supplement)
    out: dict[str, Any] = {
        "names": names,
        "shared_with_s0": shared / names if names else None,
    }
    if key == "BX2":
        out["from_supplement"] = extra / names if names else None
    return out


def evaluate(
    inputs: Inputs,
    db: Path,
    days: Sequence[DayPicks],
    segment: str,
    names: Sequence[str],
    min_t: float,
) -> dict[str, Any]:
    """The numbers and verdicts of ``names`` on one segment."""

    panel = inputs.panel
    end = bisect.bisect_right(panel.sessions, SEGMENTS[segment][1]) - 1
    keys = [CONTROL, *names, POOL, POPULATION]
    result: dict[str, Any] = {"segment": segment, "holds": {}, "hypotheses": {}}
    has_delisted = None
    for hold in HOLDS:
        curves = trade_hold(inputs, days, end, hold, keys)
        if curves is None:
            continue
        first, last = curves["first"], curves["last"]
        if hold == MAIN_HOLD:  # the judged curve's window
            has_delisted = (
                ex.delisted_count(db, panel.sessions[first], panel.sessions[last]) > 0
            )
        part: dict[str, Any] = {
            "first_session": curves["dates"][0].isoformat(),
            "last_session": curves["dates"][-1].isoformat(),
            "days": len(curves["dates"]),
            "list_dates": len(curves["kept"]),
            "keys": {},
        }
        variants = curves["variants"]
        for key in keys:
            variant = variants[key]
            marks = benchmarks(curves, key)
            span = list(range(len(curves["dates"])))
            block = bt.evaluate_block(variant, span, marks)
            block["absolute"] = (
                statistics.fmean(variant.returns) if variant.returns else None
            )
            block["excess"] = {
                name: _metrics(variant.returns, series)
                for name, series in marks.items()
            }
            block["regimes"] = bt.by_regime(variant, curves["regimes"], marks)
            windows = bt.rolling(variant, curves["dates"], marks)
            block["rolling"] = summarize_rolling(windows, list(marks))
            block["counts"] = dict(variant.counts)
            block["_windows"] = windows
            part["keys"][key] = block
        part["regime_days"] = dict(Counter(curves["regimes"]))
        part["_dates"] = curves["dates"]
        part["_returns"] = {key: variants[key].returns for key in keys}
        part["_taiex"] = curves["taiex"]
        result["holds"][str(hold)] = part
        del curves, variants
        gc.collect()
    main = result["holds"].get(str(MAIN_HOLD))
    for name in names:
        row: dict[str, Any] = {
            "label": HYPOTHESES[name]["label"],
            "overlap": overlap(days, name),
        }
        if main is None:
            row["verdict"] = ex.UNDECIDED if segment != USED else None
            row["reason"] = "no_sessions"
        else:
            block = main["keys"][name]
            excess = block["excess"][CONTROL]
            row["excess_s0"] = excess
            row["absolute"] = block["absolute"]
            row["excess_taiex"] = block["excess"][TAIEX]
            row["excess_population"] = block["excess"].get(POPULATION)
            row["days"] = main["days"]
            row["has_delisted"] = bool(has_delisted)
            if segment != USED:
                row["min_t"] = min_t
                row["verdict"] = ex.explore_judge(
                    segment,
                    main["days"],
                    bool(has_delisted),
                    excess,
                    block["absolute"],
                    min_t,
                )
            else:
                row["verdict"] = None
        result["hypotheses"][name] = row
    return result


def rebuild_segment(
    inputs: Inputs,
    db: Path,
    segment: str,
    progress: Callable[[str], None],
    population: bool = True,
) -> list[DayPicks]:
    positions = list_positions(inputs, segment)
    session, engine = bt.orm_session(db)
    days = []
    try:
        for number, at in enumerate(positions):
            needs_db = inputs.taiex_days[at] >= bt.THEME_TABLE_DATE
            days.append(rebuild(inputs, at, session if needs_db else None, population))
            if number % 100 == 0:
                progress(
                    f"rebuilt {inputs.taiex_days[at]} ({number + 1}/{len(positions)})"
                )
    finally:
        session.close()
        engine.dispose()
    return days


# --- coverage ------------------------------------------------------------------------------


def coverage(days: Sequence[DayPicks]) -> dict[str, Any]:
    """Per year: list dates, mean universe and pool sizes, BX2's supplement,
    and the S0 entries without a BX3／BX4 value.  No price but the sizes, no
    stock named."""

    by_year: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for d in days:
        year = by_year[str(d.day.year)]
        year["list_dates"] += 1
        for key, value in d.sizes.items():
            year[f"sum_{key}"] += value
        year["sum_supplement"] += len(d.supplement)
        year["s0_entries"] += d.sizes["pool_S0"]
        for name, value in d.missing.items():
            year[f"missing_{name}"] += value
        year["empty_S0_days"] += 1 if not d.picks[CONTROL] else 0
        for key, value in d.gaps.items():
            year[f"gaps_{key}"] += value
    out = {}
    for year, raw in sorted(by_year.items()):
        n = raw["list_dates"]
        row: dict[str, Any] = {
            "list_dates": int(n),
            "empty_S0_days": int(raw["empty_S0_days"]),
        }
        for key in (
            "liquid",
            CONTROL,
            "BX1",
            "BX2",
            "pool_S0",
            "pool_BX1",
            "pool_BX2",
            "supplement",
        ):
            row[f"mean_{key}"] = raw[f"sum_{key}"] / n if n else None
        for name in ("BX3", "BX4"):
            row[f"missing_share_{name}"] = (
                raw[f"missing_{name}"] / raw["s0_entries"]
                if raw["s0_entries"]
                else None
            )
        bars = raw["gaps_member_bars"]
        row["bx4_member_missing_share"] = (
            raw["gaps_member_missing"] / bars if bars else None
        )
        row["bx4_market_missing_bars"] = raw["gaps_market_missing"] / n if n else None
        out[year] = row
    return out


# --- reports --------------------------------------------------------------------------------


def _pct(value: float | None, digits: int = 2) -> str:
    return "—" if value is None else f"{value * 100:.{digits}f}%"


def _t(value: float | None) -> str:
    return "—" if value is None else f"{value:.2f}"


def _bps(value: float | None) -> str:
    return "—" if value is None else f"{value * 10_000:.2f}"


def public(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: public(v) for k, v in value.items() if not str(k).startswith("_")}
    if isinstance(value, list):
        return [public(v) for v in value]
    return value


SEGMENT_NAMES = ex.SEGMENT_NAMES


def markdown(report: Mapping[str, Any], sha256: str) -> str:
    segment = report["segment"]
    lines = [
        f"explore.json 的 sha256：`{sha256}`",
        "",
        f"# 第五十八輪 BX1～BX4 短線池比較，{SEGMENT_NAMES[segment]}（{TOOL} 第 {VERSION} 版）",
        "",
        f"- 來源：`historical_sim`（歷史模擬，純量化，不是 AI 決策）；對照 S0＝#1604 重建的現行短線池前 {TOP} 名。",
        f"- 本輪 {ROUND_SIZE} 個、累計 {CUMULATIVE} 個；探索段 t ≥ {MIN_T:g}，驗證段 t ≥ {VALIDATION_MIN_T}。",
        f"- 判定只看 K＝{MAIN_HOLD}：對 S0 前 {TOP} 名的每日超額日均與 t，且絕對報酬日均 > 0。其餘只列出。",
        f"- definitions_sha256 `{report['definitions_sha256']}`；資料：{json.dumps(report.get('copy'), ensure_ascii=False, default=str)}",
        f"- 讀到 {report['read_until']}；登記：{REGISTRATION}；決定 {DECISION}",
        "",
    ]
    lines += [
        "## 判定（K＝5）",
        "",
        "| 組 | 對加權指數超額日均（bps） | t | 對 S0 超額日均（bps） | t | 絕對報酬日均（bps） | 對母體超額日均（bps） | 日數 | 判定 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for name, row in report["hypotheses"].items():
        s0 = row.get("excess_s0") or {}
        tx = row.get("excess_taiex") or {}
        po = row.get("excess_population") or {}
        lines.append(
            f"| {NAMES[name]} | {_bps(tx.get('mean'))} | {_t(tx.get('t'))} | {_bps(s0.get('mean'))} "
            f"| {_t(s0.get('t'))} | {_bps(row.get('absolute'))} | {_bps(po.get('mean'))} "
            f"| {row.get('days', '—')} | {row.get('verdict') or '只列出'} |"
        )
    lines += ["", "## 各 K、各組（只列出）", ""]
    for hold, part in report["holds"].items():
        lines += [
            f"### K＝{hold}（{part['first_session']}～{part['last_session']}，{part['days']} 日，名單日 {part['list_dates']}）",
            "",
            "| 組 | 報酬 | 絕對日均（bps） | 對 S0 t | 對同池 t | 對母體 t | 對加權 t | 勝率 | 淨期望 | 尾損 5% | 最大回撤 | 60 日窗對 S0 > 0 | 120 日窗對 S0 > 0 |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
        for key, block in part["keys"].items():
            ex_ = block["excess"]
            roll = block["rolling"]

            def share(width):
                cell = roll.get(str(width), {}).get(f"vs_{CONTROL}")
                return _pct(cell["positive_share"], 0) if cell else "—"

            lines.append(
                f"| {NAMES[key]} | {_pct(block.get('return'))} | {_bps(block.get('absolute'))} "
                f"| {_t(ex_.get(CONTROL, {}).get('t'))} | {_t(ex_.get(POOL, {}).get('t'))} "
                f"| {_t(ex_.get(POPULATION, {}).get('t'))} | {_t(ex_.get(TAIEX, {}).get('t'))} "
                f"| {_pct(block.get('win_rate'), 1)} | {_pct(block.get('expectancy'))} "
                f"| {_pct(block.get('tail_p05'))} | {_pct(block.get('max_drawdown'))} | {share(60)} | {share(120)} |"
            )
        lines += [
            "",
            "分行情（每日報酬歸前一個交易日的行情；對 S0 超額日均 bps／t）：",
            "",
        ]
        lines += ["| 組 | " + " | ".join(bt.REGIMES[r] for r in bt.REGIMES) + " |"]
        lines += ["| --- |" + " --- |" * len(bt.REGIMES)]
        for key in report["hypotheses"]:
            block = part["keys"][key]
            cells = []
            for regime in bt.REGIMES:
                cell = block["regimes"].get(regime, {}).get(f"vs_{CONTROL}", {})
                cells.append(
                    f"{_bps(cell.get('daily_mean'))}／{_t(cell.get('t'))}（{cell.get('days', 0)} 日）"
                    if cell.get("days")
                    else "—"
                )
            lines.append(f"| {NAMES[key]} | " + " | ".join(cells) + " |")
        lines.append("")
    lines += ["## 和 S0 前 5 名的重疊（只列出）", ""]
    for name, row in report["hypotheses"].items():
        o = row["overlap"]
        extra = (
            f"，來自補充池 {_pct(o['from_supplement'], 1)}"
            if "from_supplement" in o
            else ""
        )
        lines.append(
            f"- {NAMES[name]}：{o['names']} 檔次，和 S0 重疊 {_pct(o['shared_with_s0'], 1)}{extra}"
        )
    lines += [
        "",
        "## 限制",
        "",
        "- 重疊持有期：K 份子帳戶輪流進場，t 用組合每日報酬；滾動窗互相重疊，窗的比例不是獨立樣本。",
        "- 產業：上市的分類是回溯的（RESEARCH_DB「官方產業的成員」），2024-09-30 以後沿用最後一份。",
        "- 其餘同 #1604 純量化基線的限制（法人是 23:00 重抓後的值、題材熱度等來源沒有歷史）。",
        "",
        f"耗時 {report.get('elapsed_seconds', 0):.0f} 秒，峰值 {report.get('peak_memory_gb')} GB。",
        "",
    ]
    return "\n".join(lines)


ROLLING_FIELDS = [
    "segment",
    "hold",
    "key",
    "window",
    "start",
    "end",
    "return",
    "vs_S0",
    "vs_S0_t",
    "vs_taiex",
    "win_rate",
    "expectancy",
    "tail_p05",
    "max_drawdown",
]


def write_outputs(
    out: Path, report: dict[str, Any], days: Sequence[DayPicks], panel
) -> str:
    segment = report["segment"]
    with (out / "rolling.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, ROLLING_FIELDS)
        writer.writeheader()
        for hold, part in report["holds"].items():
            for key, block in part["keys"].items():
                for row in block["_windows"]:
                    s0 = row.get(f"vs_{CONTROL}", {})
                    writer.writerow(
                        {
                            "segment": segment,
                            "hold": hold,
                            "key": key,
                            "window": row["window"],
                            "start": row["start"],
                            "end": row["end"],
                            "return": row.get("return"),
                            "vs_S0": s0.get("excess"),
                            "vs_S0_t": s0.get("t"),
                            "vs_taiex": row.get(f"vs_{TAIEX}", {}).get("excess"),
                            "win_rate": row.get("win_rate"),
                            "expectancy": row.get("expectancy"),
                            "tail_p05": row.get("tail_p05"),
                            "max_drawdown": row.get("max_drawdown"),
                        }
                    )
    with (out / "equity.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["segment", "hold", "date", "source_kind", *ALL_KEYS, TAIEX])
        for hold, part in report["holds"].items():
            returns = part["_returns"]
            for k, day in enumerate(part["_dates"]):
                writer.writerow(
                    [segment, hold, day.isoformat(), bt.HISTORICAL_SIM]
                    + [returns[key][k] if key in returns else "" for key in ALL_KEYS]
                    + [part["_taiex"][k]]
                )
    with (out / "picks.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "segment",
                "list_date",
                "source_kind",
                "key",
                "rank",
                "exchange",
                "symbol",
                "sources",
                "regime",
            ]
        )
        for d in days:
            for key in TOP_KEYS:
                if key not in d.picks:
                    continue
                pool = "BX1" if key == "BX1" else "BX2" if key == "BX2" else CONTROL
                for rank, instrument_id in enumerate(d.picks[key][:TOP], start=1):
                    exchange, symbol, _ = panel.symbols.get(instrument_id, ("", "", ""))
                    writer.writerow(
                        [
                            segment,
                            d.day.isoformat(),
                            bt.HISTORICAL_SIM,
                            key,
                            rank,
                            exchange,
                            symbol,
                            "+".join(d.sources[pool].get(instrument_id, ())),
                            d.regime,
                        ]
                    )
    path = out / "explore.json"
    path.write_text(
        json.dumps(public(report), ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    sha256 = ex.file_sha256(path)
    (out / "summary.md").write_text(markdown(report, sha256), encoding="utf-8")
    return sha256


def _header(db: Path, segment: str, command: str, read_until: date) -> dict[str, Any]:
    return {
        "tool": TOOL,
        "version": VERSION,
        "design": DESIGN,
        "registration": REGISTRATION,
        "segment": segment,
        "source_kind": bt.HISTORICAL_SIM,
        "round": ROUND,
        "round_size": ROUND_SIZE,
        "cumulative": CUMULATIVE,
        "validation_min_t": VALIDATION_MIN_T,
        "definitions_sha256": definitions_sha256(),
        "tool_commit": ex.tool_commit(),
        "command": command,
        "copy": pr.copy_facts(db),
        "read_until": read_until.isoformat(),
    }


def _load_segment(db: Path, members: Path, segment: str, out: Path) -> Inputs:
    first, last = SEGMENTS[segment]
    return load(
        db, members, first - timedelta(days=LOAD_DAYS), last, out / ex.RAW_DIR_NAME
    )


def _segment_report(
    db: Path,
    members: Path,
    out: Path,
    segment: str,
    names: Sequence[str],
    header: dict,
    min_t: float,
    progress: Callable[[str], None],
) -> tuple[dict[str, Any], list[DayPicks], Any]:
    inputs = _load_segment(db, members, segment, out)
    days = rebuild_segment(inputs, db, segment, progress)
    progress(f"{segment}: {len(days)} list dates rebuilt")
    result = evaluate(inputs, db, days, segment, names, min_t)
    report = {
        **header,
        "min_t": min_t,
        "selected": list(names),
        "list_dates": len(days),
        "first_list_date": days[0].day.isoformat() if days else None,
        "last_list_date": days[-1].day.isoformat() if days else None,
        "coverage": coverage(days),
        **result,
    }
    return report, days, inputs.panel


def run_exploration(
    db: Path,
    members: Path,
    out: Path,
    names: Sequence[str] = (),
    command: str = "",
    coverage_only: bool = False,
    progress: Callable[[str], None] = lambda text: None,
) -> dict[str, Any]:
    started = time.monotonic()
    out.mkdir(parents=True, exist_ok=True)
    end = SEGMENTS[EXPLORATION][1]
    header = _header(db, EXPLORATION, command, end)
    if coverage_only:
        inputs = _load_segment(db, members, EXPLORATION, out)
        days = rebuild_segment(inputs, db, EXPLORATION, progress, population=False)
        body = {
            **header,
            "coverage_only": True,
            "list_dates": len(days),
            "first_list_date": days[0].day.isoformat() if days else None,
            "last_list_date": days[-1].day.isoformat() if days else None,
            "coverage": coverage(days),
            "elapsed_seconds": time.monotonic() - started,
            "peak_memory_gb": lib._load("backtest_research").peak_memory_gb(),
        }
        (out / "coverage.json").write_text(
            json.dumps(body, ensure_ascii=False, indent=2, default=str) + "\n",
            encoding="utf-8",
        )
        (out / "coverage.md").write_text(coverage_markdown(body), encoding="utf-8")
        return {"out": str(out.resolve()), "coverage_only": True}
    report, days, panel = _segment_report(
        db, members, out, EXPLORATION, names, header, MIN_T, progress
    )
    report["elapsed_seconds"] = time.monotonic() - started
    report["peak_memory_gb"] = lib._load("backtest_research").peak_memory_gb()
    sha256 = write_outputs(out, report, days, panel)
    commit, finished = ex.tool_commit(), ex._now()
    mine = [
        {
            "hypothesis": name,
            "tool": TOOL,
            "round": ROUND,
            "segment": EXPLORATION,
            "version": VERSION,
            "status": "finished",
            "finished_at": finished,
            "report_sha256": sha256,
            "tool_commit": commit,
            "definitions_sha256": report["definitions_sha256"],
            "verdict": report["hypotheses"][name]["verdict"],
        }
        for name in names
    ]
    ledger = ex.ledger_path(db)
    ex.write_ledger(ledger, ex.read_ledger(ledger) + mine)
    ex.write_ledger(out / "ledger-entries.json", mine)
    return {
        "out": str(out.resolve()),
        "segment": EXPLORATION,
        "sha256": sha256,
        "verdicts": {
            name: row["verdict"] for name, row in report["hypotheses"].items()
        },
    }


def run_validation(
    db: Path,
    members: Path,
    out: Path,
    names: list[str],
    source: dict[str, str],
    command: str = "",
    progress: Callable[[str], None] = lambda text: None,
) -> dict[str, Any]:
    """``names`` on the validation segment, once: the ledger first, then the
    data; the used segment listed for the passed and forward-watch ones."""

    started = time.monotonic()
    out.mkdir(parents=True, exist_ok=True)
    ledger = ex.ledger_path(db)
    entries = ex.read_ledger(ledger)
    commit = ex.tool_commit()
    for name in names:
        entries.append(
            {
                "hypothesis": name,
                "tool": TOOL,
                "round": ROUND,
                "segment": VALIDATION,
                "version": VERSION,
                "status": "started",
                "started_at": ex._now(),
                "report_sha256": source["sha256"],
                "url": source["url"],
                "tool_commit": commit,
                "definitions_sha256": definitions_sha256(),
            }
        )
    ex.write_ledger(ledger, entries)  # before any validation data is read
    header = _header(db, VALIDATION, command, SEGMENTS[VALIDATION][1])
    report, days, panel = _segment_report(
        db, members, out, VALIDATION, names, header, VALIDATION_MIN_T, progress
    )
    report["exploration"] = source
    for entry in entries:
        if (
            entry.get("tool") == TOOL
            and entry["status"] == "started"
            and entry["hypothesis"] in names
        ):
            entry["status"] = "finished"
            entry["finished_at"] = ex._now()
            entry["verdict"] = report["hypotheses"][entry["hypothesis"]]["verdict"]
    ex.write_ledger(ledger, entries)
    listed = [
        name
        for name in names
        if report["hypotheses"][name]["verdict"] in (ex.PASSED, ex.FORWARD_WATCH)
    ]
    report["elapsed_seconds"] = time.monotonic() - started
    report["peak_memory_gb"] = lib._load("backtest_research").peak_memory_gb()
    sha256 = write_outputs(out, report, days, panel)
    if listed:  # the used segment, listed only
        del days, panel
        gc.collect()
        used_out = out / USED
        used_out.mkdir(parents=True, exist_ok=True)
        used_header = _header(db, USED, command, SEGMENTS[USED][1])
        used, used_days, used_panel = _segment_report(
            db, members, used_out, USED, listed, used_header, VALIDATION_MIN_T, progress
        )
        write_outputs(used_out, used, used_days, used_panel)
    mine = [
        entry
        for entry in entries
        if entry.get("tool") == TOOL
        and entry["hypothesis"] in names
        and entry.get("segment") == VALIDATION
    ]
    ex.write_ledger(out / "ledger-entries.json", mine)
    return {
        "out": str(out.resolve()),
        "segment": VALIDATION,
        "sha256": sha256,
        "verdicts": {
            name: row["verdict"] for name, row in report["hypotheses"].items()
        },
    }


def coverage_markdown(body: Mapping[str, Any]) -> str:
    lines = [
        f"# 第五十八輪 BX1～BX4 資料覆蓋（{TOOL} 第 {VERSION} 版，--coverage-only，不算報酬）",
        "",
        f"- 名單日 {body['list_dates']} 個：{body['first_list_date']}～{body['last_list_date']}",
        f"- definitions_sha256 `{body['definitions_sha256']}`；資料：{json.dumps(body.get('copy'), ensure_ascii=False, default=str)}",
        "",
        "| 年 | 名單日 | 1,000 張 | S0 母體 | BX1 母體 | BX2 母體 | BX2 補充 | S0 池 | BX1 池 | BX2 池 | S0 空池日 | BX3 缺值 | BX4 缺值 | BX4 成員缺金額 | 全市場缺金額根數 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]

    def n(value):
        return "—" if value is None else f"{value:.1f}"

    for year, row in body["coverage"].items():
        lines.append(
            f"| {year} | {row['list_dates']} | {n(row['mean_liquid'])} | {n(row['mean_S0'])} "
            f"| {n(row['mean_BX1'])} | {n(row['mean_BX2'])} | {n(row['mean_supplement'])} "
            f"| {n(row['mean_pool_S0'])} | {n(row['mean_pool_BX1'])} | {n(row['mean_pool_BX2'])} "
            f"| {row['empty_S0_days']} | {_pct(row['missing_share_BX3'], 1)} | {_pct(row['missing_share_BX4'], 1)} "
            f"| {_pct(row.get('bx4_member_missing_share'), 2)} | {n(row.get('bx4_market_missing_bars'))} |"
        )
    lines += [
        "",
        "檔數是每個名單日的平均；缺值是 S0 入選檔裡族群值缺的比例。"
        "BX4 成員缺金額：BX4 算到的產業成員在 65 日窗內沒有可用成交金額的根數占比；"
        "全市場缺金額根數：同一窗內全市場沒有可用成交金額的根數，每個名單日的平均。缺的根不計入合計（只列出）。",
        "",
    ]
    return "\n".join(lines)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="round58_research.py", description=__doc__)
    parser.add_argument(
        "--db", required=True, help="the research DB (/research/stock.db)"
    )
    parser.add_argument("--out", required=True)
    parser.add_argument("--segment", required=True, choices=STAGES)
    parser.add_argument("--min-free-gb", type=float, default=bt.MIN_FREE_GB)
    parser.add_argument(
        "--members",
        help="the #779 member table (default: beside the DB, research/industry_members/); "
        "its sha256 must be mainstream_research.MEMBERS_SHA256",
    )
    parser.add_argument(
        "--coverage-only",
        action="store_true",
        help="exploration only: universe and pool sizes per year, no return, no ledger",
    )
    parser.add_argument(
        "--hypotheses",
        help="exploration (required, not with --coverage-only): BX1, BX2, BX3, BX4 "
        "or some of them, comma separated; each runs once per tool version",
    )
    parser.add_argument(
        "--exploration-report", help="validation: the exploration explore.json"
    )
    parser.add_argument(
        "--exploration-sha256",
        help="validation: the sha256 quoted in the public comment",
    )
    parser.add_argument(
        "--exploration-url", help="validation: the public comment or pr-assets link"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    parser = _parser()
    args = parser.parse_args(argv)
    gate = (args.exploration_report, args.exploration_sha256, args.exploration_url)
    if args.segment == EXPLORATION and any(gate):
        parser.error("--exploration-* go with --segment validation only")
    if args.segment == VALIDATION and args.coverage_only:
        parser.error("--coverage-only goes with --segment exploration only")
    if args.hypotheses is not None and (
        args.segment == VALIDATION or args.coverage_only
    ):
        parser.error(
            "--hypotheses goes with --segment exploration only, not --coverage-only"
        )
    db = Path(args.db)
    members = Path(args.members) if args.members else ms.members_path(db)
    problems = lib._load("exit_research").refusals(db, args.min_free_gb)
    if not problems:
        problems += ms.members_problems(members)
    names: list[str] = []
    if args.segment == EXPLORATION and not args.coverage_only:
        chosen, names = ex.exploration_problems(
            db, args.hypotheses, HYPOTHESES, VERSION
        )
        problems = [*problems, *chosen]
    if problems:
        print(json.dumps({"refused": problems}, ensure_ascii=False))
        return 2
    command = "python tools/research/round58_research.py " + " ".join(argv)
    progress = lambda text: print(text, file=sys.stderr, flush=True)  # noqa: E731
    if args.segment == EXPLORATION:
        line = run_exploration(
            db,
            members,
            Path(args.out),
            names,
            command,
            args.coverage_only,
            progress=progress,
        )
    else:
        problems, names, _report = ex.validation_problems(
            db, *gate, HYPOTHESES, DESIGN, definitions_sha256()
        )
        if problems:
            print(json.dumps({"refused": problems}, ensure_ascii=False))
            return 2
        line = run_validation(
            db,
            members,
            Path(args.out),
            names,
            {
                "sha256": args.exploration_sha256.strip().lower(),
                "url": args.exploration_url,
            },
            command,
            progress=progress,
        )
    print(json.dumps(line, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
