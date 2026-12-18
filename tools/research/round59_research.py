"""Round 59 of the new-strategy exploration: BZ1～BZ5 (#1607, #1602 第二批 E).

docs/spec/evidence.md 第五十九輪：BZ1～BZ5: one fixed pool, four orderings and
their equal-weight blend, registered (#1607 decision 7832186252) before anyone
ran a tool on them.  Nothing here is a command-line option: a change of a
definition is a new code.

The pool is #1604's: ``backtest_baseline.rebuild_day`` rebuilds the evening
candidate pool (``candidate_pool_v2`` rules, the sources with a history) on
each list date T from what was known that evening; every group reads the same
40 names and only reorders them.  Each factor is scored inside the day's pool:
the names with a value ranked high first, score = 1 − (rank − 1) ÷ (names with
a value), ties sharing their mean rank; a missing value scores 0.  Equal scores
keep the pool's order (the baseline's).

- BZ1 營收獲利: the mean of the ``revenue_yoy`` and ``eps_growth_yield_raw``
  scores (the latest quarter's EPS less the same quarter's a year before,
  over T's unadjusted close; #1607 決定 7833455536).
- BZ2 估值: the ``eps_yield_raw`` score (X4's: the latest quarter's EPS × 4
  over T's unadjusted close).
- BZ3 趨勢: the ``momentum_60`` score.
- BZ4 法人: the ``institutional_flow_20`` score.
- BZ5 綜合: the mean of the BZ1～BZ4 scores.

The top ``TOP`` of each are bought at T+1's open and sold at the K-th
session's close by ``portfolio_research.simulate`` (K accounts), with #1604's
costs, limits and delisting exits (``exit_quote``, ``tradable_picks``).  K =
20 is judged; 5 and 10 are listed.  The judged comparison is the same pool,
all of it, equal weight, same engine and K (``explore_research.explore_judge``
with the pool as the population); #1604's top 5 (the pool's own order) and
TAIEX are listed.  新進／續抱 (a name also in the same group's top 5 on the
list date before is 續抱) are listed apart, never judged.

The gate, the ledgers and the public check are ``explore_research``'s, as the
other rounds: the exploration once per version, the validation once after a
published exploration report and only for the groups that passed, the used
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
from types import SimpleNamespace
from bisect import bisect_left
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backtest_baseline as bb  # noqa: E402
import evidence_lib as lib  # noqa: E402
import explore_research as ex  # noqa: E402
import feature_evidence as features  # noqa: E402
import portfolio_research as pr  # noqa: E402

VERSION = 1
DESIGN = "1607"
TOOL = "round59_research"
# The registration and the tool are one PR (#1607 decision 7832186252): the
# registration commit is that PR's merge commit, known only once merged; the
# ledger keeps the tool commit of each run.
REGISTRATION_COMMIT = "#1607 的 PR merge commit"
DECISION = (
    "https://github.com/YiCheng0608/stock-lab/issues/1607#issuecomment-7832186252"
)
EXPLORATION, VALIDATION, USED = ex.EXPLORATION, ex.VALIDATION, ex.USED
STAGES = ex.STAGES
SEGMENTS = dict(ex.SEGMENTS)
MIN_SEGMENT_DAYS = dict(ex.MIN_SEGMENT_DAYS)
MIN_T = ex.MIN_T  # the exploration's t ≥ 2
# docs 第五十九輪 門檻: 1 − Φ(z) = 0.025 ÷ 109, z = 3.5038 to the 3rd decimal;
# fixed, not computed when run.
VALIDATION_MIN_T = 3.504
ROUND = 59
ROUND_SIZE = 5
CUMULATIVE = 109  # 104 to round 58 (#1606 BX1～BX4) + BZ1～BZ5; H1 apart
RAW_DIR_NAME = ex.RAW_DIR_NAME

TOP = bb.TOP  # 5, as #1604 and the AI hold list
HOLDS = (5, 10, 20)
MAIN_HOLD = 20
# The OTC three institutions start 2014-12-01 and institutional_flow_20 needs
# 20 sessions: the first list date is the 20th session counting 2014-12-01
# as the first (explore_research.start_index, as X2).
START = ("session", date(2014, 12, 1), 20)
LOAD_DAYS = bb.LOAD_DAYS  # calendar days of bars before a segment's first T
FUNDAMENTALS = True  # the panel reads the monthly revenues and the EPS
CAPITAL_REDUCTION = True  # evidence.md 開頭「還原」(#1343), as #1604

FACTORS = (
    "revenue_yoy",
    "eps_growth_yield_raw",
    "eps_yield_raw",
    "momentum_60",
    "institutional_flow_20",
)
FACTOR_LABELS = {
    "revenue_yoy": "最新已公布月營收年增率",
    "eps_growth_yield_raw": "最新一季單季 EPS 減去年同季 ÷ T 未還原收盤",
    "eps_yield_raw": "最新一季 EPS × 4 ÷ T 未還原收盤",
    "momentum_60": "60 日報酬",
    "institutional_flow_20": "三大法人 20 日淨買超 ÷ 20 日均量",
}
# The registration (docs 第五十九輪：BZ1～BZ5), word for word.  ``score``: the
# factors whose day scores are averaged (BZ5: the groups').
HYPOTHESES: dict[str, dict[str, Any]] = {
    "BZ1": {
        "name": "營收獲利",
        "label": (
            "`revenue_yoy` 與 `eps_growth_yield_raw`（單季 EPS 年增額 ÷ T 未還原收盤）"
            "兩個池內百分位分數的平均，大者先"
        ),
        "factors": ("revenue_yoy", "eps_growth_yield_raw"),
    },
    "BZ2": {
        "name": "估值",
        "label": "`eps_yield_raw`（盈餘殖利率）的池內百分位分數，大者先",
        "factors": ("eps_yield_raw",),
    },
    "BZ3": {
        "name": "趨勢",
        "label": "`momentum_60` 的池內百分位分數，大者先",
        "factors": ("momentum_60",),
    },
    "BZ4": {
        "name": "法人",
        "label": "`institutional_flow_20` 的池內百分位分數，大者先",
        "factors": ("institutional_flow_20",),
    },
    "BZ5": {
        "name": "綜合",
        "label": "BZ1～BZ4 四個分數的平均，大者先",
        "groups": ("BZ1", "BZ2", "BZ3", "BZ4"),
    },
}
BASELINE = "baseline"  # #1604's top 5: the pool's own order (listed only)
POOL = "pool"  # the whole pool, equal weight: the judged benchmark
NEW, HELD = "new", "held"
# AC-3's three classes (#1607 decision 7832186252), from the validation.
REPLACE, ALONGSIDE, KEEP = "替換", "並列觀察", "不換"
# Values equal to TIE_DIGITS decimals are a tie: a quarter's own EPS is a
# difference of cumulative figures and may differ in the last bit only.
TIE_DIGITS = 10


# --- the scores ---------------------------------------------------------------------


def factor_values(market, instrument_id: int, day: date) -> dict[str, float | None]:
    """The five factors of one name on T, from what was known that evening."""

    item = market.panel.series.get(instrument_id)
    out: dict[str, float | None] = dict.fromkeys(FACTORS)
    if item is None:
        return out
    at = item.position.get(day)
    if at is None:
        return out
    out["revenue_yoy"] = features.revenue_yoy(item, at)
    out["eps_growth_yield_raw"] = eps_growth_yield_raw(market, item, at)
    out["eps_yield_raw"] = ex.eps_yield_raw(SimpleNamespace(market=market), item, at)
    out["momentum_60"] = FEATURE_FUNCTIONS["momentum_60"](item, at)
    out["institutional_flow_20"] = FEATURE_FUNCTIONS["institutional_flow_20"](item, at)
    return out


FEATURE_FUNCTIONS = {key: function for key, _l, _g, function in features.FEATURES}


def eps_growth_yield_raw(market, item: lib.Series, at: int) -> float | None:
    """``feature_evidence.eps_growth_yield`` over T's unadjusted close
    (``market_bars.close``), as X4's ``eps_yield_raw``: the adjusted close
    carries the actions after T up to the panel's end, a look-ahead in a
    ranking (#1607 決定 7833455536, PR #1629 review 必修 1)."""

    eps = features._quarter_eps(item, at)
    if not eps or eps[1] is None:
        return None
    raw = market.raw.get(item.instrument_id)
    close = raw[2][at] if raw is not None else None
    return (eps[0] - eps[1]) / close if close and close > 0 else None


def _finite(value: float | None) -> bool:
    return value is not None and value == value


def percentile_scores(values: Mapping[int, float | None]) -> dict[int, float]:
    """1 − (rank − 1) ÷ n over the names with a value, high first, a tie
    sharing its mean rank; a missing value scores 0."""

    present = [
        (iid, round(float(v), TIE_DIGITS)) for iid, v in values.items() if _finite(v)
    ]
    n = len(present)
    out = {iid: 0.0 for iid in values}
    present.sort(key=lambda pair: -pair[1])
    at = 0
    while at < n:
        end = at
        while end + 1 < n and present[end + 1][1] == present[at][1]:
            end += 1
        mean_rank = (at + end) / 2 + 1  # ranks at+1 .. end+1
        for k in range(at, end + 1):
            out[present[k][0]] = 1.0 - (mean_rank - 1) / n
        at = end + 1
    return out


def group_scores(
    values: Mapping[int, Mapping[str, float | None]],
) -> dict[str, dict[int, float]]:
    """Each group's score of each name in one day's pool."""

    ids = list(values)
    factor = {
        key: percentile_scores({iid: values[iid].get(key) for iid in ids})
        for key in FACTORS
    }
    out: dict[str, dict[int, float]] = {}
    for name, spec in HYPOTHESES.items():
        if "factors" in spec:
            parts = spec["factors"]
            out[name] = {
                iid: sum(factor[key][iid] for key in parts) / len(parts) for iid in ids
            }
    for name, spec in HYPOTHESES.items():
        if "groups" in spec:
            parts = spec["groups"]
            out[name] = {
                iid: sum(out[group][iid] for group in parts) / len(parts) for iid in ids
            }
    return out


def ordered(pool: Sequence[int], scores: Mapping[int, float]) -> list[int]:
    """The pool by score, high first; equal scores keep the pool's order."""

    place = {iid: k for k, iid in enumerate(pool)}
    return sorted(pool, key=lambda iid: (-scores[iid], place[iid]))


# --- one segment --------------------------------------------------------------------


def list_positions(
    panel: lib.Panel, segment: str, end: int
) -> tuple[list[int], list[date]]:
    """(indexes in ``taiex_days`` of the list dates, ``taiex_days``).

    The exploration's list dates run from ``START``; a later segment's from
    the session before its first day (its first buy on that first day).  A
    list date is kept while its next session is in the segment and the pool
    has its 241 sessions of history.
    """

    from app import candidate_pool as cp

    taiex_days = [day for day in panel.sessions if day in panel.index_close]
    position = {day: k for k, day in enumerate(panel.sessions)}
    first_day, _last = SEGMENTS[segment]
    if first_day is None:
        base = ex.start_index(taiex_days, START)
        if base is None:
            return [], taiex_days
    else:
        base = max(bisect_left(taiex_days, first_day), 1) - 1
    history = cp.DEFAULT_CONFIG.history_sessions
    chosen = [
        at
        for at in range(base, len(taiex_days))
        if at + 1 >= history and position[taiex_days[at]] + 1 <= end
    ]
    return chosen, taiex_days


def rebuild(
    market, db: Path, segment: str, end: int, progress: Callable[[str], None]
) -> list[dict[str, Any]]:
    """Each list date's pool (in the pool's order) and the five factors."""

    panel = market.panel
    chosen, taiex_days = list_positions(panel, segment, end)
    session, engine = bb.orm_session(db)
    days = []
    try:
        for number, at in enumerate(chosen):
            item = bb.slim(bb.rebuild_day(panel, taiex_days, at, session))
            pool = [pick.instrument_id for pick in item.candidate]
            days.append(
                {
                    "day": item.day,
                    "regime": item.regime,
                    "pool": pool,
                    "values": {
                        iid: factor_values(market, iid, item.day) for iid in pool
                    },
                }
            )
            if number % 100 == 0:
                progress(f"rebuilt {item.day} ({number + 1}/{len(chosen)})")
    finally:
        session.close()
        engine.dispose()
    return days


def orderings(days: Sequence[Mapping[str, Any]]) -> dict[str, list[list[int]]]:
    """Each group's ordered pool per list date; the baseline and the pool are
    the pool's own order."""

    out: dict[str, list[list[int]]] = {
        name: [] for name in (*HYPOTHESES, BASELINE, POOL)
    }
    for item in days:
        pool = list(item["pool"])
        scores = group_scores(item["values"])
        for name in HYPOTHESES:
            out[name].append(ordered(pool, scores[name]))
        out[BASELINE].append(pool)
        out[POOL].append(pool)
    return out


def tags_of(
    picks: Mapping[int, Sequence[int]], kept: Sequence[int]
) -> dict[tuple[int, int], str]:
    """{(buy session, name): 新進 or 續抱} of the top ``TOP`` bought each day:
    續抱 when the name was in the same group's top on the list date before
    (the first list date of a segment: all 新進)."""

    out: dict[tuple[int, int], str] = {}
    before: set[int] = set()
    for at in kept:
        s = at + 1
        top = list(picks.get(s, []))[:TOP]
        for iid in top:
            out[(s, iid)] = HELD if iid in before else NEW
        before = set(top)
    return out


def split_block(
    positions: Sequence[Any],
    pool_positions: Sequence[Any],
    tags: Mapping[tuple[int, int], str],
    hold: int,
) -> dict[str, Any]:
    """新進 and 續抱 apart: each trade net of costs less the mean of the whole
    pool's trades bought the same session with the same K, averaged by list
    date; t with ``overlap=K`` (overlapping holds are not independent)."""

    pool_by: dict[int, list[float]] = {}
    for position in pool_positions:
        value = bb.trade_return(position)
        if value is not None:
            pool_by.setdefault(position.bought, []).append(value)
    pool_mean = {s: statistics.fmean(v) for s, v in pool_by.items()}
    out: dict[str, Any] = {}
    counts = Counter()
    for tag in (NEW, HELD):
        by_day: dict[int, list[float]] = {}
        returns = []
        for position in positions:
            if tags.get((position.bought, position.instrument_id)) != tag:
                continue
            value = bb.trade_return(position)
            if value is None or position.bought not in pool_mean:
                continue
            returns.append(value)
            by_day.setdefault(position.bought, []).append(
                value - pool_mean[position.bought]
            )
        counts[tag] = len(returns)
        series = [statistics.fmean(by_day[s]) for s in sorted(by_day)]
        out[tag] = {
            "list_dates": len(series),
            "excess_mean": statistics.fmean(series) if series else None,
            "t": lib.t_stat(series, overlap=hold),
            **bb.trade_block(returns),
        }
    total = counts[NEW] + counts[HELD]
    out["held_share"] = counts[HELD] / total if total else None
    return out


def simulate_segment(
    market,
    days: Sequence[Mapping[str, Any]],
    statuses: Mapping[int, str],
    end: int,
    regimes_at: Mapping[date, str],
    names: Sequence[str],
    progress: Callable[[str], None] = lambda text: None,
) -> dict[str, Any]:
    """Every K of ``names``, the baseline and the whole pool on one segment."""

    panel = market.panel
    position = {day: k for k, day in enumerate(panel.sessions)}
    ended = bb.last_bars(panel, statuses)
    quote = bb.exit_quote(market, ended)
    order = orderings(days)
    at_of = [position[item["day"]] for item in days]
    out: dict[str, Any] = {}
    for hold in HOLDS:
        span = bb.variant_span(at_of, end, hold)
        if span is None:
            continue
        kept, first, last = span
        index = {at: k for k, at in enumerate(at_of)}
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
        runs: dict[str, Any] = {}
        for name in (POOL, BASELINE, *names):
            counts: Counter = Counter()
            picks = bb.tradable_picks(
                {at + 1: order[name][index[at]] for at in kept}, ended, counts
            )
            top = None if name == POOL else TOP
            simulation = pr.simulate(picks, quote, first, last, hold, top)
            runs[name] = (simulation, picks, counts)
        pool_returns = pr.daily_returns(runs[POOL][0].equity)
        base_returns = pr.daily_returns(runs[BASELINE][0].equity)
        for name, (simulation, picks, counts) in runs.items():
            variant = bb.Variant(
                "candidate_pool",
                hold,
                name,
                pr.daily_returns(simulation.equity),
                [(p.bought - first, bb.trade_return(p)) for p in simulation.positions],
                {**dict(simulation.counts), **dict(counts)},
            )
            marks: dict[str, Sequence[float | None]] = {"taiex": taiex}
            if name != POOL:
                marks = {"pool": pool_returns, "taiex": taiex}
                if name != BASELINE:
                    marks["baseline"] = base_returns
            windows = bb.rolling(variant, dates, marks)
            entry = {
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
                "all": bb.evaluate_block(variant, list(range(len(dates))), marks),
                "regimes": bb.by_regime(variant, regimes, marks),
                "rolling": bb.summarize_rolling(windows),
                "counts": variant.counts,
                "_windows": windows,
            }
            if name not in (POOL,):
                tags = tags_of(picks, kept)
                entry["split"] = split_block(
                    simulation.positions, runs[POOL][0].positions, tags, hold
                )
                entry["_tags"] = tags
            out.setdefault(name, {})[str(hold)] = entry
        progress(f"K={hold} done")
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


def ac3_class(verdict: str | None, vs_baseline_mean: float | None) -> str:
    """#1607 decision 7832186252: 替換 = the validation passed and beat #1604's
    top 5; 並列觀察 = passed without beating it, or 前瞻觀察; else 不換."""

    if verdict == ex.PASSED:
        if vs_baseline_mean is not None and vs_baseline_mean > 0:
            return REPLACE
        return ALONGSIDE
    if verdict == ex.FORWARD_WATCH:
        return ALONGSIDE
    return KEEP


# --- definitions and runs -------------------------------------------------------------


def _source_sha256(function: Callable) -> str:
    return hashlib.sha256(inspect.getsource(function).encode("utf-8")).hexdigest()


def _exclusions_sha256() -> str:
    path = lib.research_report().EXCLUSIONS_PATH
    return hashlib.sha256(path.read_bytes()).hexdigest()


def imported_functions() -> list[Callable]:
    """The code the pool, the factors, the engine and the verdicts run, by
    source: ``backtest_baseline.VERSION`` and ``candidate_pool`` do not step
    with their edits (PR #1629 review 必修 2)."""

    from app import candidate_pool as cp

    return [
        bb.rebuild_day, bb.slim, bb.liquid_of, bb.ratios_of, bb.bars_of,
        bb._merge, bb._with_themes, bb.regime_of, bb.regimes_by_day,
        bb.last_bars, bb.exit_quote, bb.tradable_picks, bb.trade_return,
        bb.variant_span, bb.evaluate_block, bb.excess_block, bb.trade_block,
        bb.rolling, bb.by_regime, bb.window_ends,
        cp.PoolConfig, cp.Entry, cp.Context, cp.stock_features, cp.select_entries,
        cp.mops_hits, cp.revenue_hits, cp.chips_hits, cp.price_hits,
        cp.theme_memberships, cp._bar_hit, cp._month_before, cp._percentiles,
        cp._mean, cp._clean, cp._pair,
        features._quarter_eps, features._revenues_known, features._latest_revenue,
        features._yoy, features.revenue_yoy, features._momentum, features._flow,
        ex.eps_yield_raw, ex.explore_judge, ex.start_index,
        pr.simulate, pr.daily_returns, pr.load_market,
    ]  # fmt: skip


def definitions() -> dict[str, Any]:
    from app import candidate_pool as cp

    er = lib._load("exit_research")
    return {
        "version": VERSION,
        "design": DESIGN,
        "hypotheses": HYPOTHESES,
        "factors": FACTOR_LABELS,
        "factor_keys": FACTORS,
        "features": [
            [key, label, group]
            for key, label, group, _f in features.FEATURES
            if key in FACTORS
        ],
        "benchmarks": [BASELINE, POOL],
        "regimes": bb.REGIMES,
        "source_kind": bb.HISTORICAL_SIM,
        "report": [GROUP_NAMES, ROLLING_FIELDS],
        "score": "1 - (rank - 1) / n over the names with a value, high first, "
        "ties at their mean rank; missing 0; equal scores keep the pool's order",
        "tie_digits": TIE_DIGITS,
        "tags": "held when in the same group's top on the list date before",
        "top": TOP,
        "holds": HOLDS,
        "main_hold": MAIN_HOLD,
        "start": START,
        "load_days": LOAD_DAYS,
        "load": {"fundamentals": FUNDAMENTALS, "capital_reduction": CAPITAL_REDUCTION},
        # evidence.md 開頭「還原」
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
        ],  # exit_research.daily_limit by the bar's date (#922)
        "bar_exclusions": _exclusions_sha256(),
        "segments": SEGMENTS,
        "min_segment_days": MIN_SEGMENT_DAYS,
        "min_t": MIN_T,
        "validation_min_t": VALIDATION_MIN_T,
        "round": [ROUND, ROUND_SIZE, CUMULATIVE],
        "costs": [pr.SLIPPAGE, pr.FEE, pr.TAX],
        "ac3": [REPLACE, ALONGSIDE, KEEP],
        "tools": {
            "backtest_baseline": bb.VERSION,
            "feature_evidence": [features.VERSION, features.SHARED_VERSION],
            "explore_research": ex.VERSION,
            "portfolio_research": pr.VERSION,
        },
        "pool": {
            "config": cp.DEFAULT_CONFIG.as_json(),
            "version": cp.CANDIDATE_POOL_VERSION,
            "tiers": cp.SOURCE_TIERS,
            "orderless_tier": cp.ORDERLESS_TIER,
            "theme_cap_exempt": sorted(cp.THEME_CAP_EXEMPT_TIERS),
            "sources": bb.CANDIDATE_KEPT,
            "theme_table_date": bb.THEME_TABLE_DATE,
            "history_days": bb.LOAD_DAYS,
        },
        "code": {
            f"{function.__module__}.{function.__qualname__}": _source_sha256(function)
            for function in imported_functions()
        },
    }


def definitions_sha256() -> str:
    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load(db: Path, segment: str, raw_dir: Path):
    """The panel for one segment: from its first T less ``LOAD_DAYS`` to its
    last day, nothing after it read; with revenues and EPS."""

    first_day, last_day = SEGMENTS[segment]
    anchor = START[1] if first_day is None else first_day
    return pr.load_market(
        db,
        anchor - timedelta(days=LOAD_DAYS),
        raw_dir,
        fundamentals=FUNDAMENTALS,
        end=last_day,
        capital_reduction=CAPITAL_REDUCTION,
    )


def statuses_of(db: Path) -> dict[int, str]:
    con = lib.connect_read_only(db)
    try:
        return dict(con.execute("select id, status from instruments"))
    finally:
        con.close()


def segment_end(panel: lib.Panel, segment: str) -> int:
    return bisect_left(panel.sessions, SEGMENTS[segment][1] + timedelta(days=1)) - 1


def coverage(days: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Per year: pool names and the share of them with each factor."""

    years: dict[str, Counter] = {}
    for item in days:
        year = str(item["day"].year)
        counter = years.setdefault(year, Counter())
        for values in item["values"].values():
            counter["names"] += 1
            for key in FACTORS:
                if _finite(values.get(key)):
                    counter[key] += 1
        counter["days"] += 1
    return {
        year: {
            "days": c["days"],
            "names": c["names"],
            **{key: (c[key] / c["names"] if c["names"] else None) for key in FACTORS},
        }
        for year, c in sorted(years.items())
    }


def run_segment(
    db: Path,
    out: Path,
    segment: str,
    names: Sequence[str],
    min_t: float,
    progress: Callable[[str], None],
    coverage_only: bool = False,
) -> dict[str, Any]:
    market = load(db, segment, out / RAW_DIR_NAME)
    panel = market.panel
    end = segment_end(panel, segment)
    days = rebuild(market, db, segment, end, progress)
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
        market,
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
        main = sims[name][str(MAIN_HOLD)]
        verdict = judge(main, segment, has_delisted, min_t)
        result["verdicts"][name] = verdict
        if segment == VALIDATION:
            vs = main["all"].get("vs_baseline", {})
            result.setdefault("classes", {})[name] = ac3_class(
                verdict, vs.get("daily_mean")
            )
    result["_picks"] = picks_rows(segment, days, sims, panel)
    return result


def picks_rows(segment, days, sims, panel) -> list[dict[str, Any]]:
    order = orderings(days)
    rows = []
    position = {day: k for k, day in enumerate(panel.sessions)}
    ats = [position[item["day"]] for item in days]
    for name in (*HYPOTHESES, BASELINE):
        if name not in sims:
            continue
        # The tags of the list written here, every list date (PR #1629 review
        # 建議 2); the split's are of the names bought, list dates of K=20.
        tags = tags_of({at + 1: order[name][k] for k, at in enumerate(ats)}, ats)
        for k, item in enumerate(days):
            s = position[item["day"]] + 1
            for rank, iid in enumerate(order[name][k][:TOP], start=1):
                exchange, symbol, _ = panel.symbols.get(iid, ("", "", ""))
                rows.append(
                    {
                        "segment": segment,
                        "list_date": item["day"].isoformat(),
                        "group": name,
                        "rank": rank,
                        "exchange": exchange,
                        "symbol": symbol,
                        "tag": tags.get((s, iid), ""),
                        "source_kind": bb.HISTORICAL_SIM,
                    }
                )
    return rows


# --- output -------------------------------------------------------------------------


GROUP_NAMES = {
    **{name: f"{name} {spec['name']}" for name, spec in HYPOTHESES.items()},
    BASELINE: "#1604 前 5 名（池的名次，只列出）",
    POOL: "同池全部（判定的基準）",
}


def public(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: public(v) for k, v in value.items() if not str(k).startswith("_")}
    if isinstance(value, list):
        return [public(v) for v in value]
    return value


def _vs(block: Mapping[str, Any], name: str) -> str:
    vs = block.get(f"vs_{name}") or {}
    if not vs.get("days"):
        return "—"
    return (
        f"{lib.pct(vs.get('excess'))}（日均 {lib.pct(vs.get('daily_mean'), 3)}，"
        f"t {lib.num(vs.get('t'), 2)}）"
    )


def group_table(groups: Mapping[str, Any], hold: int) -> list[str]:
    lines = [
        "| 組 | 對加權指數超額 | 對同池超額 | 對 #1604 前 5 名超額 | 絕對報酬日均 | 報酬 "
        "| 勝率 | 淨期望 | 尾損 p05 | 最大回撤 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for name in (*HYPOTHESES, BASELINE, POOL):
        entry = groups.get(name, {}).get(str(hold))
        if entry is None:
            continue
        block = entry["all"]
        lines.append(
            f"| {GROUP_NAMES[name]} | {_vs(block, 'taiex')} | {_vs(block, 'pool')} "
            f"| {_vs(block, 'baseline')} | {lib.pct(entry['absolute'], 3)} "
            f"| {lib.pct(block.get('return'))} | {lib.pct(block.get('win_rate'), 1)} "
            f"| {lib.pct(block.get('expectancy'))} | {lib.pct(block.get('tail_p05'))} "
            f"| {lib.pct(block.get('max_drawdown'))} |"
        )
    return lines


def split_table(groups: Mapping[str, Any], hold: int) -> list[str]:
    lines = [
        "| 組 | 續抱占比 | 新進：名單日、超額均值（t）、筆數、勝率、淨期望 "
        "| 續抱：名單日、超額均值（t）、筆數、勝率、淨期望 |",
        "| --- | --- | --- | --- |",
    ]

    def cell(part: Mapping[str, Any]) -> str:
        return (
            f"{part.get('list_dates', 0)} 天、{lib.pct(part.get('excess_mean'))}"
            f"（t {lib.num(part.get('t'), 2)}）、{part.get('trades', 0)} 筆、"
            f"{lib.pct(part.get('win_rate'), 1)}、{lib.pct(part.get('expectancy'))}"
        )

    for name in (*HYPOTHESES, BASELINE):
        entry = groups.get(name, {}).get(str(hold))
        if entry is None or "split" not in entry:
            continue
        split = entry["split"]
        lines.append(
            f"| {GROUP_NAMES[name]} | {lib.pct(split.get('held_share'), 1)} "
            f"| {cell(split[NEW])} | {cell(split[HELD])} |"
        )
    return lines


def regime_table(groups: Mapping[str, Any]) -> list[str]:
    lines = [
        "| 組 | 行情 | 日數 | 對同池超額 | 對加權指數超額 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for name in (*HYPOTHESES, BASELINE):
        entry = groups.get(name, {}).get(str(MAIN_HOLD))
        if entry is None:
            continue
        for regime, block in entry["regimes"].items():
            lines.append(
                f"| {GROUP_NAMES[name]} | {bb.REGIMES[regime]} | {block['days']} "
                f"| {_vs(block, 'pool')} | {_vs(block, 'taiex')} |"
            )
    return lines


def rolling_table(groups: Mapping[str, Any]) -> list[str]:
    lines = [
        "| 組 | 窗 | 窗數 | 對同池超額 > 0 的比例（中位數、最小） "
        "| 對加權指數超額 > 0 的比例（中位數、最小） |",
        "| --- | --- | --- | --- | --- |",
    ]
    for name in (*HYPOTHESES, BASELINE):
        entry = groups.get(name, {}).get(str(MAIN_HOLD))
        if entry is None:
            continue
        for width, part in entry["rolling"].items():
            cells = []
            for key in ("pool", "taiex"):
                vs = part.get(f"vs_{key}")
                cells.append(
                    "—"
                    if not vs
                    else f"{lib.pct(vs['positive_share'], 0)}（{lib.pct(vs['median'])}、"
                    f"{lib.pct(vs['min'])}）"
                )
            lines.append(
                f"| {GROUP_NAMES[name]} | {width} | {part.get('windows', 0)} "
                f"| {cells[0]} | {cells[1]} |"
            )
    return lines


def coverage_table(cov: Mapping[str, Any]) -> list[str]:
    lines = [
        "| 年 | 名單日 | 池內檔次 | " + " | ".join(f"`{k}`" for k in FACTORS) + " |",
        "| --- | --- | --- | " + " | ".join("---" for _ in FACTORS) + " |",
    ]
    for year, row in cov.items():
        lines.append(
            f"| {year} | {row['days']} | {row['names']} | "
            + " | ".join(lib.pct(row[k], 1) for k in FACTORS)
            + " |"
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
    lines += ["| 組 | 判定（K＝20，對同池全部） | AC-3 |", "| --- | --- | --- |"]
    for code, verdict in part["verdicts"].items():
        lines.append(
            f"| {GROUP_NAMES[code]} | {verdict} | {part.get('classes', {}).get(code, '—')} |"
        )
    lines.append("")
    for hold in HOLDS:
        label = "主看" if hold == MAIN_HOLD else "只列出（診斷）"
        lines += [
            f"### K＝{hold}（{label}）",
            "",
            *group_table(part["groups"], hold),
            "",
        ]
        lines += [f"#### 新進與續抱（K＝{hold}，只列出）", ""]
        lines += [*split_table(part["groups"], hold), ""]
    lines += ["### 分行情（K＝20，只列出）", "", *regime_table(part["groups"]), ""]
    lines += [
        "### 滾動 60／120 日（K＝20，只列出）",
        "",
        *rolling_table(part["groups"]),
        "",
    ]
    lines += ["### 各因子有值的比例", "", *coverage_table(part["coverage"]), ""]
    return lines


def overview_markdown(
    report: Mapping[str, Any], sha256: str, name: str = "explore"
) -> str:
    """The first line is the report JSON's sha256, as every round's (the
    public comment quotes it; PR #1629 review 必修 4)."""

    lines = [
        f"{name}.json 的 sha256：`{sha256}`",
        "",
        f"# 第五十九輪 BZ1～BZ5（round59_research 第 {VERSION} 版，{report['segment']}）",
        "",
        "來源標示：**歷史模擬**（`historical_sim`），#1604 重建的候選池，不呼叫 LLM，不是當時的 AI 決策。",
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
        "- 判定只看 K＝20 前 5 名對同池全部的每日超額（`explore_judge`）；對 #1604 前 5 名、對加權指數、"
        "分行情、滾動窗、新進與續抱、K＝5、10 都只列出。重疊持有以組合的每日報酬算，不把每筆當獨立樣本。",
        "",
    ]
    for key in ("exploration", "validation", "used"):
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
        for name, holds in part.get("groups", {}).items():
            for hold, entry in holds.items():
                for row in entry.get("_windows", []):
                    rolling.append(
                        {
                            "segment": key,
                            "group": name,
                            "hold": hold,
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
    fields = ["segment", "list_date", "group", "rank", "exchange", "symbol", "tag"]
    with (out / "picks.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=[*fields, "source_kind"])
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
        db, out, EXPLORATION, list(names), MIN_T, progress, coverage_only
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
    part = run_segment(db, out, VALIDATION, names, VALIDATION_MIN_T, progress)
    report = {**header, "exploration": source, "segments": {VALIDATION: part}}
    report["hypotheses"] = {
        name: {"verdict": part["verdicts"][name], "class": part["classes"][name]}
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
    # The validation's report first: a failing used segment loses nothing
    # (PR #1629 review 建議 5); the used one then rewrites it with its part.
    write_csvs(out, report)
    sha256 = _finish(out, report, started, "explore")
    passed = [name for name in names if part["verdicts"][name] == ex.PASSED]
    if passed:  # the used segment only for the passed ones, listed
        gc.collect()
        report["segments"][USED] = run_segment(
            db, out, USED, passed, VALIDATION_MIN_T, progress
        )
        write_csvs(out, report)
        sha256 = _finish(out, report, started, "explore")
    return {
        "out": str(out.resolve()),
        "segment": VALIDATION,
        "sha256": sha256,
        "verdicts": part["verdicts"],
        "classes": part["classes"],
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="round59_research.py", description=__doc__)
    parser.add_argument(
        "--db", required=True, help="the research DB (/research/stock.db)"
    )
    parser.add_argument("--out", required=True)
    parser.add_argument("--segment", required=True, choices=STAGES)
    parser.add_argument("--min-free-gb", type=float, default=bb.MIN_FREE_GB)
    parser.add_argument(
        "--coverage-only",
        action="store_true",
        help="exploration only: the pool and each factor's share with a value per "
        "year, no return, no ledger",
    )
    parser.add_argument(
        "--hypotheses",
        help="exploration (required, not with --coverage-only): BZ1～BZ5 or some "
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
    problems = lib._load("exit_research").refusals(db, args.min_free_gb)
    names: list[str] = []
    if args.segment == EXPLORATION and not args.coverage_only:
        chosen, names = ex.exploration_problems(
            db, args.hypotheses, HYPOTHESES, VERSION
        )
        problems = [*problems, *chosen]
    if problems:
        print(json.dumps({"refused": problems}, ensure_ascii=False))
        return 2
    command = "python tools/research/round59_research.py " + " ".join(argv)
    progress = lambda text: print(text, file=sys.stderr, flush=True)  # noqa: E731
    if args.segment == EXPLORATION:
        line = run_exploration(
            db, Path(args.out), names, command, args.coverage_only, progress=progress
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
