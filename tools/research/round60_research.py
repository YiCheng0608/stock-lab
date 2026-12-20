"""Round 60 of the new-strategy exploration: CC1～CC3 (#1701, #1695 期 2).

docs/spec/evidence.md 第六十輪：CC1～CC3: three holding-period hypotheses on
#1604's rebuilt pools, registered (#1701 decision 7891302386) before anyone
ran a tool on them.  Nothing here is a command-line option: a change of a
definition is a new code.

Each list date T rebuilds both evening pools (``backtest_baseline.rebuild_day``)
from what was known that evening.  A hypothesis reorders one pool: the names
meeting its condition first, in the pool's order, then the others in the
pool's order; the top ``TOP`` are bought (never cash for a short list: the
pool loses at these K, cash would read as skill).

- CC1 強勢突破 (the short pool, K = 5): T's close above the highest high of
  the 240 sessions before T (``short_pool.breakout_hits`` with
  ``breakout_sessions`` = 240).
- CC2 主流動能 (the candidate pool, K = 10): the name's official industry is
  one of T's five mainstream groups (round 3's M1 group strength,
  ``mainstream_research.signal_day`` and ``group_members``).
- CC3 趨勢延續 (the candidate pool, K = 10): close > MA20 > MA60 on T and
  MA20 above its value 5 sessions before (adjusted closes, the pool's 241
  sessions).

Judged against the same pool, all of it, equal weight, same engine and K
(``explore_research.explore_judge`` with the pool as the population), and
the absolute daily mean must be above 0.  Listed only: TAIEX (first in the
report), the grid's cell of the same pool and K (#1697, the pool's own top
5), the daily overlap with that cell, CC1's overlap with H2 (X2's top 20 on
the same T), the counts of names meeting each condition, and perf_panel's
trade statistics (``hold_grid.variant_block``: the first buy of a name only).

The gate, the ledgers and the public check are ``explore_research``'s, as the
other rounds: the exploration once per version, the validation once after a
published exploration report and only for the ones that passed, the used
segment only for the ones that passed the validation.
"""

from __future__ import annotations

import argparse
import csv
import gc
import hashlib
import inspect
import json
import statistics
import sys
import time
from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backtest_baseline as bb  # noqa: E402
import evidence_lib as lib  # noqa: E402
import explore_research as ex  # noqa: E402
import feature_evidence as features  # noqa: E402
import hold_grid as hg  # noqa: E402
import mainstream_research as ms  # noqa: E402
import portfolio_research as pr  # noqa: E402

VERSION = 1
DESIGN = "1701"
TOOL = "round60_research"
# The registration and the tool are one PR (#1701 decision 7891302386): the
# registration commit is that PR's merge commit, known only once merged; the
# ledger keeps the tool commit of each run.
REGISTRATION_COMMIT = "#1701 的 PR merge commit"
DECISION = (
    "https://github.com/YiCheng0608/stock-lab/issues/1701#issuecomment-7891302386"
)
EXPLORATION, VALIDATION, USED = ex.EXPLORATION, ex.VALIDATION, ex.USED
STAGES = ex.STAGES
# #1604's segments: a list date T in the segment with T+1 in it too; the
# exploration from #1604's FIRST_T (the OTC institutions on 5 days).
SEGMENTS: dict[str, tuple[date, date]] = {
    EXPLORATION: (bb.FIRST_T, ex.SEGMENTS[EXPLORATION][1]),
    VALIDATION: ex.SEGMENTS[VALIDATION],
    USED: ex.SEGMENTS[USED],
}
MIN_SEGMENT_DAYS = dict(ex.MIN_SEGMENT_DAYS)
MIN_T = ex.MIN_T  # the exploration's t ≥ 2
# docs 第六十輪 門檻: 1 − Φ(z) = 0.025 ÷ 112, z = 3.5110 to the 3rd decimal;
# fixed, not computed when run.
VALIDATION_MIN_T = 3.511
ROUND = 60
ROUND_SIZE = 3
CUMULATIVE = 112  # 109 to round 59 (#1607 BZ1～BZ5) + CC1～CC3; H1 apart
RAW_DIR_NAME = ex.RAW_DIR_NAME

TOP = bb.TOP  # 5, as #1604 and the AI lists
LOAD_DAYS = bb.LOAD_DAYS  # calendar days of bars before a segment's first T
CAPITAL_REDUCTION = True  # evidence.md 開頭「還原」(#1343), as #1604
SHORT, CANDIDATE = "short_pool", "candidate_pool"
NEW_HIGH_SESSIONS = 240  # CC1: the sessions before T whose highest high T beats
TREND_FAST, TREND_SLOW, TREND_SLOPE = 20, 60, 5  # CC3: MA20, MA60, MA20 5 back
X2 = "X2"  # H2's definition (explore_research 第 2 版), CC1's overlap
POPULATION_LOTS = lib.DEFAULT_MIN_LOTS  # X2's and M1's universe: 1,000 lots

# The registration (docs 第六十輪：CC1～CC3), word for word.
HYPOTHESES: dict[str, dict[str, Any]] = {
    "CC1": {
        "name": "強勢突破",
        "pool": SHORT,
        "hold": 5,
        "condition": "new_high_240",
        "label": (
            "短線池 S0 裡 T 收盤 > 前 240 個交易日（不含 T）的最高價的先，"
            "其餘照 S0 的名次；取前 5 名、K＝5"
        ),
    },
    "CC2": {
        "name": "主流動能",
        "pool": CANDIDATE,
        "hold": 10,
        "condition": "mainstream",
        "label": (
            "候選池裡所屬官方產業是 T 日主流族群前 5 個（第三輪 M1 的族群強弱）的先，"
            "其餘照池的名次；取前 5 名、K＝10"
        ),
    },
    "CC3": {
        "name": "趨勢延續",
        "pool": CANDIDATE,
        "hold": 10,
        "condition": "trend",
        "label": (
            "候選池裡 T 收盤 > MA20 > MA60 且 MA20 高於 5 個交易日前的 MA20 的先，"
            "其餘照池的名次；取前 5 名、K＝10"
        ),
    },
}
BASELINE, POOL = "top5", "pool"  # the grid's cell (listed) and the judged pool
POOL_LABELS = {SHORT: "短線池", CANDIDATE: "候選池"}
# #1701 decision 7891302386 第 1 點: a validation pass whose excess over the
# grid's cell has t ≤ 0 is the pool's order, not the condition.
POOL_ORDER = "超額主要來自池的名次，條件沒有看出額外的貢獻"
CONDITION = "條件對網格那一格也有正的超額（t > 0）"


def bench(pool: str, key: str) -> str:
    return f"{pool}:{key}"


# --- the conditions -------------------------------------------------------------------


def new_high_ids(
    panel: lib.Panel,
    day: date,
    sessions: Sequence[date],
    index_close: Sequence[float],
    ids: Sequence[int],
    bars: Mapping[int, Any],
) -> set[int]:
    """CC1: ``short_pool.breakout_hits`` over 240 sessions on ``ids`` (a
    missing high reads the close; a session with neither: not met)."""

    from app import short_pool as sp

    config = replace(sp.DEFAULT_SHORT_CONFIG, breakout_sessions=NEW_HIGH_SESSIONS)
    members = {instrument_id: 0.0 for instrument_id in ids}
    ctx = bb.pool_context(
        panel, day, sessions, index_close, members, {}, bars, {}, config
    )
    return {instrument_id for instrument_id, _hit in sp.breakout_hits(ctx)}


def trend_ids(ids: Sequence[int], bars: Mapping[int, Any]) -> set[int]:
    """CC3: close > MA20 > MA60 on T and MA20 above MA20 of 5 sessions
    before; a missing close among the last 60: not met."""

    out = set()
    for instrument_id in ids:
        held = bars.get(instrument_id)
        if held is None or len(held.close) < TREND_SLOW:
            continue
        closes = held.close[-TREND_SLOW:]
        if any(value is None for value in closes):
            continue
        fast = statistics.fmean(closes[-TREND_FAST:])
        slow = statistics.fmean(closes)
        before = statistics.fmean(closes[-TREND_FAST - TREND_SLOPE : -TREND_SLOPE])
        if closes[-1] > fast > slow and fast > before:
            out.add(instrument_id)
    return out


def mainstream_ids(
    members_ctx, at: int, ids: Sequence[int]
) -> tuple[set[int], dict[str, Any]]:
    """CC2: the names of ``ids`` in one of T's mainstream groups (M1's
    ``signal_day``: no TAIEX 240-session return or no ranked group, none)."""

    day = members_ctx.panel.sessions[at]
    found = ms.signal_day(members_ctx, at)
    info = {"taiex": found.taiex, "groups": [g.group_id for g in found.groups]}
    if not found.groups:
        return set(), info
    groups, _retro, _remapped = ms.group_members(members_ctx, day)
    chosen: set[int] = set()
    for group in found.groups:
        chosen |= groups.get(group.group_id, set())
    return {instrument_id for instrument_id in ids if instrument_id in chosen}, info


def x2_names(base_ctx, panel: lib.Panel, day: date) -> list[int]:
    """X2's (H2's) top 20 on T, ``explore_research`` 第 2 版的定義."""

    spec = ex.HYPOTHESES[X2]
    members = lib.universe(panel, day, POPULATION_LOTS)
    rows, _missing = ex._rank(base_ctx, spec, day, members)
    return [row[0] for row in rows[: spec["top"]]]


def ordered(pool: Sequence[int], met: set[int]) -> list[int]:
    """The names meeting the condition first, each part in the pool's order."""

    return [i for i in pool if i in met] + [i for i in pool if i not in met]


def share(mine: Sequence[int], other: Sequence[int]) -> float | None:
    """|mine ∩ other| ÷ |mine|; None when either is empty."""

    if not mine or not other:
        return None
    return len(set(mine) & set(other)) / len(mine)


# --- loading and rebuilding ---------------------------------------------------------


@dataclass
class Inputs:
    market: Any
    members: Any  # mainstream_research.Context on the same panel
    base: Any  # explore_research.Context for X2
    taiex_days: list[date] = field(default_factory=list)

    @property
    def panel(self) -> lib.Panel:
        return self.market.panel


def load(db: Path, members: Path, segment: str, raw_dir: Path) -> Inputs:
    """The panel for one segment: from its first T less ``LOAD_DAYS`` to its
    last day, nothing after it read (bars, member snapshots)."""

    first_day, last_day = SEGMENTS[segment]
    market = pr.load_market(
        db,
        first_day - timedelta(days=LOAD_DAYS),
        raw_dir,
        end=last_day,
        capital_reduction=CAPITAL_REDUCTION,
    )
    inputs = Inputs(
        market,
        ms.build_context(market, ms.read_members(members, last_day)),
        ex.Context(market),
    )
    inputs.taiex_days = [
        d for d in market.panel.sessions if d in market.panel.index_close
    ]
    return inputs


def segment_end(panel: lib.Panel, segment: str) -> int:
    return bisect_right(panel.sessions, SEGMENTS[segment][1]) - 1


def list_positions(inputs: Inputs, segment: str, end: int) -> list[int]:
    """Indexes in ``taiex_days`` of the segment's list dates: T in the
    segment, 240 sessions behind it, T+1 still in the segment."""

    from app import candidate_pool as cp

    first, last = SEGMENTS[segment]
    position = {d: k for k, d in enumerate(inputs.panel.sessions)}
    history = cp.DEFAULT_CONFIG.history_sessions
    return [
        at
        for at, day in enumerate(inputs.taiex_days)
        if first <= day <= last and at + 1 >= history and position[day] + 1 <= end
    ]


def rebuild_one(inputs: Inputs, at: int, db) -> dict[str, Any]:
    """One list date: both pools (``rebuild_day``), the three conditions and
    X2's list."""

    from app import candidate_pool as cp

    panel = inputs.panel
    taiex_days = inputs.taiex_days
    item = bb.slim(bb.rebuild_day(panel, taiex_days, at, db))
    day = item.day
    sessions = bb.window_sessions(taiex_days, at, cp.DEFAULT_CONFIG.history_sessions)
    index_close = [panel.index_close[d] for d in sessions]
    pools = {
        SHORT: [pick.instrument_id for pick in item.short],
        CANDIDATE: [pick.instrument_id for pick in item.candidate],
    }
    need = set(pools[SHORT]) | set(pools[CANDIDATE])
    bars = {iid: bb.bars_of(panel.series[iid], sessions) for iid in need}
    s_at = bisect_left(panel.sessions, day)
    main, info = mainstream_ids(inputs.members, s_at, pools[CANDIDATE])
    met = {
        "CC1": new_high_ids(panel, day, sessions, index_close, pools[SHORT], bars),
        "CC2": main,
        "CC3": trend_ids(pools[CANDIDATE], bars),
    }
    return {
        "day": day,
        "regime": item.regime,
        "pools": pools,
        "met": met,
        "mainstream": info,
        "x2": x2_names(inputs.base, panel, day),
    }


def rebuild(
    inputs: Inputs, db: Path, segment: str, end: int, progress: Callable[[str], None]
) -> list[dict[str, Any]]:
    chosen = list_positions(inputs, segment, end)
    session, engine = bb.orm_session(db)
    days = []
    try:
        for number, at in enumerate(chosen):
            days.append(rebuild_one(inputs, at, session))
            if number % 100 == 0:
                progress(
                    f"rebuilt {inputs.taiex_days[at]} ({number + 1}/{len(chosen)})"
                )
    finally:
        session.close()
        engine.dispose()
    return days


def orderings(days: Sequence[Mapping[str, Any]]) -> dict[str, list[list[int]]]:
    """Each hypothesis's ordered pool per list date; each pool's own order
    (the grid's cell and the whole pool)."""

    out: dict[str, list[list[int]]] = {}
    for pool in (SHORT, CANDIDATE):
        out[bench(pool, BASELINE)] = [list(d["pools"][pool]) for d in days]
        out[bench(pool, POOL)] = out[bench(pool, BASELINE)]
    for name, spec in HYPOTHESES.items():
        out[name] = [ordered(d["pools"][spec["pool"]], d["met"][name]) for d in days]
    return out


# --- coverage (no return) ---------------------------------------------------------------


def coverage(days: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Per year and hypothesis: list dates, the mean pool size, the names
    meeting the condition (mean per day, days with 0, days with ≥ TOP), the
    overlap with the grid's cell; CC1's with X2; CC2's days without TAIEX or
    without a ranked group."""

    order = orderings(days)
    years: dict[str, dict[str, Counter]] = {}
    overlaps: dict[str, dict[str, list[float]]] = {}
    for k, item in enumerate(days):
        year = str(item["day"].year)
        for name, spec in HYPOTHESES.items():
            c = years.setdefault(year, {}).setdefault(name, Counter())
            pool = item["pools"][spec["pool"]]
            met = len(item["met"][name])
            c["days"] += 1
            c["pool"] += len(pool)
            c["met"] += met
            c["zero"] += met == 0
            c["full"] += met >= TOP
            mine = order[name][k][:TOP]
            lists = overlaps.setdefault(year, {})
            value = share(mine, pool[:TOP])
            if value is not None:
                lists.setdefault(name, []).append(value)
            if name == "CC1":
                value = share(mine, item["x2"])
                if value is not None:
                    lists.setdefault("CC1_X2", []).append(value)
            if name == "CC2":
                c["no_taiex"] += not item["mainstream"]["taiex"]
                c["no_group"] += not item["mainstream"]["groups"]
    out: dict[str, Any] = {}
    for year in sorted(years):
        out[year] = {}
        for name, c in years[year].items():
            days_ = c["days"]
            row = {
                "days": days_,
                "mean_pool": c["pool"] / days_ if days_ else None,
                "mean_met": c["met"] / days_ if days_ else None,
                "zero_days": c["zero"],
                "full_days": c["full"],
            }
            values = overlaps.get(year, {}).get(name, [])
            row["overlap_top5"] = statistics.fmean(values) if values else None
            if name == "CC1":
                values = overlaps.get(year, {}).get("CC1_X2", [])
                row["overlap_x2"] = statistics.fmean(values) if values else None
                row["overlap_x2_days"] = len(values)
            if name == "CC2":
                row["no_taiex_days"] = c["no_taiex"]
                row["no_group_days"] = c["no_group"]
            out[year][name] = row
    return out


# --- trading ------------------------------------------------------------------------------


def simulate_segment(
    market,
    days: Sequence[Mapping[str, Any]],
    statuses: Mapping[int, str],
    end: int,
    regimes_at: Mapping[date, str],
    names: Sequence[str],
    progress: Callable[[str], None] = lambda text: None,
) -> dict[str, Any]:
    """``names`` with their pool and K, and each (pool, K)'s grid cell and
    whole pool, on one segment."""

    panel = market.panel
    position = {day: k for k, day in enumerate(panel.sessions)}
    ended = bb.last_bars(panel, statuses)
    quote = bb.exit_quote(market, ended)
    order = orderings(days)
    at_of = [position[item["day"]] for item in days]
    index = {at: k for k, at in enumerate(at_of)}
    out: dict[str, Any] = {}
    cells = sorted({(HYPOTHESES[n]["pool"], HYPOTHESES[n]["hold"]) for n in names})
    for pool, hold in cells:
        span = bb.variant_span(at_of, end, hold)
        if span is None:
            continue
        kept, first, last = span
        dates = panel.sessions[first : last + 1]
        taiex: list[float | None] = []
        for s in range(first, last + 1):
            now = panel.index_close.get(panel.sessions[s])
            before = panel.index_close.get(panel.sessions[s - 1])
            taiex.append(now / before - 1.0 if now and before and before > 0 else None)
        regimes = [
            regimes_at.get(panel.sessions[s - 1], "unknown")
            for s in range(first, last + 1)
        ]
        mine = [
            n
            for n in names
            if HYPOTHESES[n]["pool"] == pool and HYPOTHESES[n]["hold"] == hold
        ]
        returns: dict[str, list[float]] = {}
        for key in (bench(pool, POOL), bench(pool, BASELINE), *mine):
            top = None if key == bench(pool, POOL) else TOP
            counts: Counter = Counter()
            picks = bb.tradable_picks(
                {at + 1: order[key][index[at]] for at in kept}, ended, counts
            )
            simulation = pr.simulate(picks, quote, first, last, hold, top)
            variant = bb.Variant(
                pool,
                hold,
                key,
                pr.daily_returns(simulation.equity),
                [(p.bought - first, bb.trade_return(p)) for p in simulation.positions],
                {**dict(simulation.counts), **dict(counts)},
            )
            returns[key] = variant.returns
            marks: dict[str, Sequence[float | None]] = {"taiex": taiex}
            if key != bench(pool, POOL):
                marks = {"pool": returns[bench(pool, POOL)], "taiex": taiex}
                if key != bench(pool, BASELINE):
                    marks["baseline"] = returns[bench(pool, BASELINE)]
            data = {
                "_positions": simulation.positions,
                "_dates": dates,
                "_regimes": regimes,
            }
            stats, windows, duplicates = hg.variant_block(
                data, variant, marks, first_only=key != bench(pool, POOL)
            )
            gone = 0
            for at in kept:
                _, missed = hg.due_names(order[key][index[at]], at + 1, ended, top)
                gone += missed
            out[key] = {
                "pool": pool,
                "hold": hold,
                "source_kind": bb.HISTORICAL_SIM,
                "first_list_date": panel.sessions[kept[0]].isoformat(),
                "last_list_date": panel.sessions[kept[-1]].isoformat(),
                "list_dates": len(kept),
                "first_session": dates[0].isoformat(),
                "last_session": dates[-1].isoformat(),
                "days": len(dates),
                "absolute": statistics.fmean(variant.returns)
                if variant.returns
                else None,
                "fills": hg.fills(
                    variant.counts, gone, simulation.positions, duplicates
                ),
                **stats,
                "_windows": windows,
            }
            progress(f"{key} K={hold} done")
    return out


def judge(
    entry: Mapping[str, Any], stage: str, has_delisted: bool, min_t: float
) -> str:
    vs = entry["all"].get("vs_pool", {})
    return ex.explore_judge(
        stage,
        entry["days"],
        has_delisted,
        {"mean": vs.get("daily_mean"), "t": vs.get("t")},
        entry["absolute"],
        min_t,
    )


def attribution(verdict: str | None, vs_baseline_t: float | None) -> str | None:
    """#1701 decision 7891302386 第 1 點, written before any return: a
    validation pass whose excess over the grid's cell has t ≤ 0 (or no t)
    is the pool's order."""

    if verdict != ex.PASSED:
        return None
    if vs_baseline_t is None or vs_baseline_t <= 0:
        return POOL_ORDER
    return CONDITION


# --- definitions ----------------------------------------------------------------------------


def _source_sha256(function: Callable) -> str:
    return hashlib.sha256(inspect.getsource(function).encode("utf-8")).hexdigest()


def _module_name(function: Callable) -> str:
    module = function.__module__
    return TOOL if module == "__main__" else module


def imported_functions() -> list[Callable]:
    """The code the pools, the conditions, the engine and the verdicts run,
    by source: ``backtest_baseline.VERSION`` and the product modules do not
    step with their edits."""

    from app import candidate_pool as cp
    from app import short_pool as sp

    er = lib._load("exit_research")
    report = lib.research_report()
    return [
        bb.rebuild_day, bb.slim, bb.liquid_of, bb.ratios_of, bb.bars_of,
        bb.short_entries, bb.pool_context, bb.window_sessions,
        bb._merge, bb._with_themes, bb.regime_of, bb.regimes_by_day,
        bb.last_bars, bb.exit_quote, bb.tradable_picks, bb.trade_return,
        bb.variant_span, bb.evaluate_block, bb.excess_block, bb.trade_block,
        bb.rolling, bb.by_regime, bb.window_ends, bb.summarize_rolling,
        cp.PoolConfig, cp.Entry, cp.Context, cp.stock_features, cp.select_entries,
        cp.mops_hits, cp.revenue_hits, cp.chips_hits, cp.price_hits,
        cp.theme_memberships, cp._bar_hit,
        sp.ShortPoolConfig, sp.volume_up_hits, sp.breakout_hits, sp._renamed,
        ms.signal_day, ms.group_members, ms.group_of, ms.instrument_on,
        ms.snapshot_on, ms.rank_groups, ms.rank_items, ms.top_count,
        ms.window_returns, ms.taiex_return, ms.read_members, ms.build_context,
        ex._rank, ex.explore_judge, ex.value_of,
        hg.variant_block, hg.payoff_ratio, hg.due_names, hg.fills, hg.first_flags,
        pr.simulate, pr.daily_returns, pr.max_drawdown, pr.load_market,
        er.daily_limit, er.price_limits,
        report.load_actions, report.load_exclusions, lib.universe, lib.t_stat,
        lib.average_lots, features._momentum,
        *OWN_CODE,
    ]  # fmt: skip


def definitions() -> dict[str, Any]:
    from app import candidate_pool as cp
    from app import short_pool as sp

    er = lib._load("exit_research")
    return {
        "version": VERSION,
        "design": DESIGN,
        "hypotheses": HYPOTHESES,
        "top": TOP,
        "new_high_sessions": NEW_HIGH_SESSIONS,
        "trend": [TREND_FAST, TREND_SLOW, TREND_SLOPE],
        "x2": [X2, ex.HYPOTHESES[X2], ex.VERSION],
        "population_lots": POPULATION_LOTS,
        "benchmarks": [BASELINE, POOL],
        "attribution": [POOL_ORDER, CONDITION],
        "regimes": bb.REGIMES,
        "source_kind": bb.HISTORICAL_SIM,
        "load_days": LOAD_DAYS,
        "capital_reduction": CAPITAL_REDUCTION,
        "adjust": {
            "factor": pr.REDUCTION_RULE,
            "table": pr.REDUCTION_TABLE,
            "reasons": list(pr.REDUCTION_REASONS),
            "fields": [list(names) for names in pr.REDUCTION_FIELDS],
        },
        "limit": [
            str(er.LIMIT_BEFORE_WIDENING),
            str(er.LIMIT_WIDENED_ON),
            str(er.LIMIT),
        ],
        "bar_exclusions": hashlib.sha256(
            lib.research_report().EXCLUSIONS_PATH.read_bytes()
        ).hexdigest(),
        "segments": SEGMENTS,
        "min_segment_days": MIN_SEGMENT_DAYS,
        "min_t": MIN_T,
        "validation_min_t": VALIDATION_MIN_T,
        "round": [ROUND, ROUND_SIZE, CUMULATIVE],
        "costs": [pr.SLIPPAGE, pr.FEE, pr.TAX],
        "members": [
            ms.MEMBERS_SHA256,
            ms.SOURCE_EXCHANGES,
            ms.RETROACTIVE,
            ms.WINDOW,
            ms.GROUP_COUNT,
            ms.MIN_MEMBERS,
            ms.DEDUP_OVERLAP,
            # every constant M1's group strength reads (TOP_SHARE_DIVISOR,
            # MIN_TOP_MEMBERS, REMAP_2023, MIN_LOTS, the member table's
            # definitions): its own hash (PR #1702 review 必修 1)
            ms.definitions_sha256(),
        ],
        "tools": {
            "backtest_baseline": bb.VERSION,
            "hold_grid": hg.VERSION,
            "mainstream_research": ms.VERSION,
            "explore_research": ex.VERSION,
            "portfolio_research": pr.VERSION,
        },
        "pools": {
            "candidate": cp.DEFAULT_CONFIG.as_json(),
            "candidate_version": cp.CANDIDATE_POOL_VERSION,
            "candidate_tiers": cp.SOURCE_TIERS,
            "candidate_sources": bb.CANDIDATE_KEPT,
            "short": sp.DEFAULT_SHORT_CONFIG.as_json(),
            "short_tiers": sp.SHORT_SOURCE_TIERS,
            "short_sources": bb.SHORT_KEPT,
            "theme_table_date": bb.THEME_TABLE_DATE,
        },
        "report": [ROLLING_FIELDS, PICK_FIELDS, POOL_LABELS],
        "code": {
            f"{_module_name(function)}.{function.__qualname__}": _source_sha256(
                function
            )
            for function in imported_functions()
        },
    }


def definitions_sha256() -> str:
    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- one segment ----------------------------------------------------------------------------


def statuses_of(db: Path) -> dict[int, str]:
    con = lib.connect_read_only(db)
    try:
        return dict(con.execute("select id, status from instruments"))
    finally:
        con.close()


def run_segment(
    db: Path,
    members: Path,
    out: Path,
    segment: str,
    names: Sequence[str],
    min_t: float,
    progress: Callable[[str], None],
    coverage_only: bool = False,
) -> dict[str, Any]:
    inputs = load(db, members, segment, out / RAW_DIR_NAME)
    panel = inputs.panel
    end = segment_end(panel, segment)
    days = rebuild(inputs, db, segment, end, progress)
    if not days:
        raise SystemExit(f"no list date in the {segment} segment")
    result: dict[str, Any] = {
        "segment": segment,
        "first_list_date": days[0]["day"].isoformat(),
        "last_list_date": days[-1]["day"].isoformat(),
        "list_dates": len(days),
        "regime_days": dict(Counter(item["regime"] for item in days)),
        "coverage": coverage(days),
    }
    if coverage_only:
        return result
    first = days[0]["day"]
    last = panel.sessions[end]
    has_delisted = ex.delisted_count(db, first, last) > 0
    sims = simulate_segment(
        inputs.market,
        days,
        statuses_of(db),
        end,
        bb.regimes_by_day(panel),
        names,
        progress,
    )
    result["has_delisted"] = has_delisted
    result["groups"] = sims
    result["verdicts"] = {}
    for name in names if segment in STAGES else ():  # the used one: listed
        verdict = judge(sims[name], segment, has_delisted, min_t)
        result["verdicts"][name] = verdict
        if segment == VALIDATION:
            vs = sims[name]["all"].get("vs_baseline", {})
            result.setdefault("attribution", {})[name] = attribution(
                verdict, vs.get("t")
            )
    result["_picks"] = picks_rows(segment, days, names, panel)
    return result


PICK_FIELDS = ["segment", "list_date", "group", "rank", "exchange", "symbol", "met"]


def picks_rows(segment, days, names, panel) -> list[dict[str, Any]]:
    order = orderings(days)
    pools = sorted({HYPOTHESES[n]["pool"] for n in names})
    rows = []
    for key in (*names, *(bench(p, BASELINE) for p in pools)):
        met_name = key if key in HYPOTHESES else None
        for k, item in enumerate(days):
            met = item["met"][met_name] if met_name else set()
            for rank, iid in enumerate(order[key][k][:TOP], start=1):
                exchange, symbol, _ = panel.symbols.get(iid, ("", "", ""))
                rows.append(
                    {
                        "segment": segment,
                        "list_date": item["day"].isoformat(),
                        "group": key,
                        "rank": rank,
                        "exchange": exchange,
                        "symbol": symbol,
                        "met": int(iid in met) if met_name else "",
                        "source_kind": bb.HISTORICAL_SIM,
                    }
                )
    return rows


# --- output ---------------------------------------------------------------------------------


def group_name(key: str) -> str:
    if key in HYPOTHESES:
        spec = HYPOTHESES[key]
        return f"{key} {spec['name']}（{POOL_LABELS[spec['pool']]}，K＝{spec['hold']}）"
    pool, kind = key.split(":")
    if kind == BASELINE:
        return f"{POOL_LABELS[pool]}前 5 名（期 1 網格那一格，只列出）"
    return f"{POOL_LABELS[pool]}全部（判定的基準）"


def public(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: public(v) for k, v in value.items() if not str(k).startswith("_")}
    if isinstance(value, list):
        return [public(v) for v in value]
    if isinstance(value, set):
        return sorted(value)
    return value


def _vs(block: Mapping[str, Any], name: str) -> str:
    vs = block.get(f"vs_{name}") or {}
    if not vs.get("days"):
        return "—"
    return (
        f"{lib.pct(vs.get('excess'))}（日均 {lib.pct(vs.get('daily_mean'), 3)}，"
        f"t {lib.num(vs.get('t'), 2)}）"
    )


def group_table(groups: Mapping[str, Any]) -> list[str]:
    lines = [
        "| 組 | 對加權指數超額 | 對同池超額 | 對網格那一格超額 | 絕對報酬日均 | 報酬 "
        "| 勝率 | 淨期望 | 盈虧比 | 尾損 p05 | 最大回撤 | 成交率 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for key, entry in groups.items():
        block = entry["all"]
        lines.append(
            f"| {group_name(key)} | {_vs(block, 'taiex')} | {_vs(block, 'pool')} "
            f"| {_vs(block, 'baseline')} | {lib.pct(entry['absolute'], 3)} "
            f"| {lib.pct(block.get('return'))} | {lib.pct(block.get('win_rate'), 1)} "
            f"| {lib.pct(block.get('expectancy'))} | {lib.num(block.get('payoff_ratio'), 2)} "
            f"| {lib.pct(block.get('tail_p05'))} | {lib.pct(block.get('max_drawdown'))} "
            f"| {lib.pct(entry['fills'].get('fill_rate'), 1)} |"
        )
    return lines


def regime_table(groups: Mapping[str, Any]) -> list[str]:
    lines = [
        "| 組 | 行情 | 日數 | 對同池超額 | 對加權指數超額 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for key, entry in groups.items():
        if key.endswith(f":{POOL}"):
            continue
        for regime, block in entry["regimes"].items():
            lines.append(
                f"| {group_name(key)} | {bb.REGIMES[regime]} | {block['days']} "
                f"| {_vs(block, 'pool')} | {_vs(block, 'taiex')} |"
            )
    return lines


def rolling_table(groups: Mapping[str, Any]) -> list[str]:
    lines = [
        "| 組 | 窗 | 窗數 | 對同池超額 > 0 的比例（中位數、最小） "
        "| 對加權指數超額 > 0 的比例（中位數、最小） |",
        "| --- | --- | --- | --- | --- |",
    ]
    for key, entry in groups.items():
        if key.endswith(f":{POOL}"):
            continue
        for width, part in entry["rolling"].items():
            cells = []
            for name in ("pool", "taiex"):
                vs = part.get(f"vs_{name}")
                cells.append(
                    "—"
                    if not vs
                    else f"{lib.pct(vs['positive_share'], 0)}（{lib.pct(vs['median'])}、"
                    f"{lib.pct(vs['min'])}）"
                )
            lines.append(
                f"| {group_name(key)} | {width} | {part.get('windows', 0)} "
                f"| {cells[0]} | {cells[1]} |"
            )
    return lines


def coverage_table(cov: Mapping[str, Any]) -> list[str]:
    lines = [
        "| 年 | 假設 | 名單日 | 池平均檔數 | 符合條件每天平均 | 0 檔的天數 | ≥ 5 檔的天數 "
        "| 和網格那一格前 5 名的重疊 | 其他 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for year, rows in cov.items():
        for name, row in rows.items():
            other = ""
            if name == "CC1":
                other = (
                    f"和 H2（X2 前 20 名）的重疊 {lib.pct(row.get('overlap_x2'), 1)}"
                    f"（{row.get('overlap_x2_days', 0)} 天）"
                )
            if name == "CC2":
                other = (
                    f"TAIEX 不足 {row.get('no_taiex_days', 0)} 天、"
                    f"沒有主流族群 {row.get('no_group_days', 0)} 天"
                )
            lines.append(
                f"| {year} | {name} | {row['days']} | {lib.num(row['mean_pool'], 1)} "
                f"| {lib.num(row['mean_met'], 2)} | {row['zero_days']} | {row['full_days']} "
                f"| {lib.pct(row.get('overlap_top5'), 1)} | {other} |"
            )
    return lines


def segment_markdown(part: Mapping[str, Any]) -> list[str]:
    name = ex.SEGMENT_NAMES[part["segment"]]
    lines = [
        f"## {name}（名單日 {part['first_list_date']}～{part['last_list_date']}，"
        f"{part['list_dates']} 天）",
        "",
    ]
    if "groups" not in part:
        return [*lines, *coverage_table(part["coverage"]), ""]
    lines += ["| 假設 | 判定（對同池全部） | 歸因（驗證段） |", "| --- | --- | --- |"]
    for code, verdict in part["verdicts"].items():
        lines.append(
            f"| {group_name(code)} | {verdict} "
            f"| {part.get('attribution', {}).get(code) or '—'} |"
        )
    lines += [
        "",
        "### 數字（每筆統計只算同一檔的第一筆）",
        "",
        *group_table(part["groups"]),
        "",
    ]
    lines += ["### 分行情（只列出）", "", *regime_table(part["groups"]), ""]
    lines += ["### 滾動 60／120 日（只列出）", "", *rolling_table(part["groups"]), ""]
    lines += ["### 符合條件的檔數與重疊", "", *coverage_table(part["coverage"]), ""]
    return lines


def overview_markdown(
    report: Mapping[str, Any], sha256: str, name: str = "explore"
) -> str:
    """The first line is the report JSON's sha256 (the public comment quotes it)."""

    lines = [
        f"{name}.json 的 sha256：`{sha256}`",
        "",
        f"# 第六十輪 CC1～CC3（round60_research 第 {VERSION} 版，{report['segment']}）",
        "",
        "來源標示：**歷史模擬**（`historical_sim`），#1604 重建的短線池與候選池，不呼叫 LLM，不是當時的 AI 決策。",
        "",
        f"- 登記：{DECISION}；登記 commit：{REGISTRATION_COMMIT}",
        f"- 本輪 {ROUND_SIZE} 個、累計 {CUMULATIVE} 個；探索段 t ≥ {MIN_T:g}，驗證段 t ≥ {VALIDATION_MIN_T}",
        f"- `definitions_sha256` `{report['definitions_sha256']}`",
        f"- 副本：{json.dumps(report.get('copy'), ensure_ascii=False, default=str)}",
        f"- 命令：`{report.get('command', '')}`",
    ]
    source = report.get("exploration")
    if source:
        lines.append(f"- 探索段報告：{source['url']}（sha256 `{source['sha256']}`）")
    lines += [
        "- 揭露：K 是看過期 1 網格（探索段與已用段）選的，探索段 t 偏高；CC2、CC3 補滿的部分繼承候選池"
        " K＝10 前 5 名對同池的優勢（探索段 t 3.07），探索段幾乎不是篩選，真正的檢定是驗證段那一次。",
        "- 判定看前 5 名對同池全部的每日超額（`explore_judge`），另要絕對報酬日均 > 0；對加權指數、"
        "對網格那一格、分行情、滾動窗、重疊都只列出。重疊持有以組合的每日報酬算，不把每筆當獨立樣本。",
        f"- 驗證段通過但對網格那一格的超額 t ≤ 0：「{POOL_ORDER}」。",
        "",
    ]
    for key in (EXPLORATION, VALIDATION, USED):
        part = report.get("segments", {}).get(key)
        if part:
            lines += segment_markdown(part)
    lines.append(
        f"耗時 {report.get('elapsed_seconds', 0):.1f} 秒，峰值記憶體 "
        f"{report.get('peak_memory_gb')} GB"
    )
    return "\n".join(lines) + "\n"


ROLLING_FIELDS = [
    "segment",
    "group",
    "hold",
    "window",
    "start",
    "end",
    "days",
    "return",
    "vs_pool",
    "vs_baseline",
    "vs_taiex",
    "trades",
    "win_rate",
    "expectancy",
    "tail_p05",
    "max_drawdown",
    "source_kind",
]


def write_csvs(out: Path, report: Mapping[str, Any]) -> None:
    picks = []
    rolling = []
    for key, part in report.get("segments", {}).items():
        picks += part.get("_picks", [])
        for name, entry in part.get("groups", {}).items():
            for row in entry.get("_windows", []):
                rolling.append(
                    {
                        "segment": key,
                        "group": name,
                        "hold": entry["hold"],
                        **{
                            f: row.get(f)
                            for f in ROLLING_FIELDS
                            if f in row and not f.startswith("vs_")
                        },
                        **{
                            f"vs_{b}": (row.get(f"vs_{b}") or {}).get("excess")
                            for b in ("pool", "baseline", "taiex")
                        },
                        "source_kind": bb.HISTORICAL_SIM,
                    }
                )
    with (out / "picks.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=[*PICK_FIELDS, "source_kind"])
        writer.writeheader()
        writer.writerows(picks)
    with (out / "rolling.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=ROLLING_FIELDS)
        writer.writeheader()
        writer.writerows(rolling)


def _header(db: Path, segment: str, command: str) -> dict[str, Any]:
    return {
        "tool": TOOL,
        "version": VERSION,
        "design": DESIGN,
        "registration_commit": REGISTRATION_COMMIT,
        "segment": segment,
        "round": ROUND,
        "round_size": ROUND_SIZE,
        "cumulative": CUMULATIVE,
        "validation_min_t": VALIDATION_MIN_T,
        "definitions_sha256": definitions_sha256(),
        "tool_commit": ex.tool_commit(),
        "command": command,
        "copy": pr.copy_facts(db),
        "source_kind": bb.HISTORICAL_SIM,
    }


def _finish(out: Path, report: dict[str, Any], started: float, name: str) -> str:
    report["elapsed_seconds"] = round(time.monotonic() - started, 1)
    report["peak_memory_gb"] = lib._load("backtest_research").peak_memory_gb()
    path = out / f"{name}.json"
    path.write_text(
        json.dumps(public(report), ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    sha256 = ex.file_sha256(path)
    (out / f"{name}.md").write_text(
        overview_markdown(report, sha256, name), encoding="utf-8"
    )
    return sha256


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
    header = _header(db, EXPLORATION, command)
    part = run_segment(
        db, members, out, EXPLORATION, list(names), MIN_T, progress, coverage_only
    )
    if coverage_only:
        report = {**header, "coverage_only": True, "segments": {EXPLORATION: part}}
        _finish(out, report, started, "coverage")
        return {"out": str(out.resolve()), "coverage_only": True}
    report = {**header, "selected": list(names), "segments": {EXPLORATION: part}}
    report["hypotheses"] = {name: {"verdict": part["verdicts"][name]} for name in names}
    write_csvs(out, report)
    sha256 = _finish(out, report, started, "explore")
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
            "verdict": part["verdicts"][name],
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
        "verdicts": part["verdicts"],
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
    data; the used segment for the ones that passed."""

    started = time.monotonic()
    out.mkdir(parents=True, exist_ok=True)
    commit = ex.tool_commit()
    ledger = ex.ledger_path(db)
    entries = ex.read_ledger(ledger)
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
    header = _header(db, VALIDATION, command)
    part = run_segment(db, members, out, VALIDATION, names, VALIDATION_MIN_T, progress)
    report = {**header, "exploration": source, "segments": {VALIDATION: part}}
    report["hypotheses"] = {
        name: {
            "verdict": part["verdicts"][name],
            "attribution": part["attribution"][name],
        }
        for name in names
    }
    for entry in entries:
        if (
            entry.get("tool") == TOOL
            and entry["status"] == "started"
            and entry["hypothesis"] in part["verdicts"]
        ):
            entry["status"] = "finished"
            entry["finished_at"] = ex._now()
            entry["verdict"] = part["verdicts"][entry["hypothesis"]]
    ex.write_ledger(ledger, entries)
    mine = [
        entry
        for entry in entries
        if entry.get("tool") == TOOL
        and entry["hypothesis"] in names
        and entry.get("segment") == VALIDATION
    ]
    ex.write_ledger(out / "ledger-entries.json", mine)
    # The validation's report first: a failing used segment loses nothing.
    write_csvs(out, report)
    sha256 = _finish(out, report, started, "explore")
    passed = [name for name in names if part["verdicts"][name] == ex.PASSED]
    if passed:  # the used segment only for the passed ones, listed
        gc.collect()
        report["segments"][USED] = run_segment(
            db, members, out, USED, passed, VALIDATION_MIN_T, progress
        )
        write_csvs(out, report)
        sha256 = _finish(out, report, started, "explore")
    return {
        "out": str(out.resolve()),
        "segment": VALIDATION,
        "sha256": sha256,
        "verdicts": part["verdicts"],
        "attribution": part["attribution"],
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="round60_research.py", description=__doc__)
    parser.add_argument(
        "--db", required=True, help="the research DB (/research/stock.db)"
    )
    parser.add_argument("--out", required=True)
    parser.add_argument("--segment", required=True, choices=STAGES)
    parser.add_argument(
        "--members",
        help="the #779 member table (default: research/industry_members/ beside the DB)",
    )
    parser.add_argument("--min-free-gb", type=float, default=bb.MIN_FREE_GB)
    parser.add_argument(
        "--coverage-only",
        action="store_true",
        help="exploration only: the names meeting each condition and the overlaps "
        "per year, no return, no ledger",
    )
    parser.add_argument(
        "--hypotheses",
        help="exploration (required, not with --coverage-only): CC1～CC3 or some "
        "of them, comma separated; each runs once per tool version",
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
    command = "python tools/research/round60_research.py " + " ".join(argv)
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


# This tool's own functions, fixed when the module loads: a test that swaps
# one of them (a spy) does not change the definitions, an edit of one does.
OWN_CODE = (
    new_high_ids, trend_ids, mainstream_ids, x2_names, ordered, share,
    rebuild_one, orderings, coverage, simulate_segment, judge, attribution,
    list_positions, load, run_segment,
)  # fmt: skip


if __name__ == "__main__":
    sys.exit(main())
