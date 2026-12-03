"""Scoring the AI short list against what happened (Issue #1233).

The rules are ``ai_short_score_v1`` (docs/spec/ai_short.md 對答案), fixed before
the first short reading was scored; any change is a new ``SCORE_VERSION``
(``RULES`` and the spec section are pinned by a snapshot test).  Pure
functions only: no database and no clock.  ``worker.ai_short_score`` loads the
bars and writes the rows into ``ai_list_scores`` (the hold list's table,
told apart by ``score_version``); ``worker.ai_list_score_report`` reads them in
its short segment.

The returns and the market population are ``premarket_score_v1``'s own
functions, the open check and the pick fields ``ai_list_score_v1``'s, called
and not copied; nothing of either version is changed.

``ai_levels`` is ``tracking_v2`` over at most ``LEVELS_SESSIONS`` sessions:
the caller loads no bar after session 5 and settles at 5, so a pick with no
trigger by then is closed at session 5's close (``time_exit``).
``app.tracking`` is unchanged: its ``settle`` already takes the horizon.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Iterable, Sequence

from . import ai_list_score as hold
from . import premarket_score as v1
from .tracking import (
    EXECUTION_SLIPPAGE_BPS,
    ROUND_TRIP_TRANSACTION_COST_BPS,
    TRACKING_RULES_V2,
)

SCORE_VERSION = "ai_short_score_v1"
STOCK, OVERALL = v1.STOCK, v1.OVERALL
STOCK_HORIZONS = {"t1": 1, "t3": 3, "t5": 5}
# ai_levels is tracked over at most this many sessions and read at this horizon.
LEVELS_SESSIONS = 5
LEVELS_HORIZON = "t5"
# The second population: the short pool's universe (#1223 Q4 A, short_pool_v1).
UNIVERSE_MIN_AVERAGE_LOTS = 5000.0
UNIVERSE_SESSIONS = 20
MIN_GROUP_COMPARABLE = 20
INSUFFICIENT_SAMPLE = hold.INSUFFICIENT_SAMPLE

TARGET_HIT = hold.TARGET_HIT
STOP_HIT = hold.STOP_HIT
TIME_EXIT = "time_exit"
TRIGGERS = (TARGET_HIT, STOP_HIT, TIME_EXIT)
LEVELS_CHECK_FAILED = hold.LEVELS_CHECK_FAILED
NO_DATA = v1.NO_DATA
EMPTY_SIDE = v1.EMPTY_SIDE
NO_POOL = "no_pool"
NO_UNIVERSE = "no_universe"
# The comparisons of the overall row: (key, the population it is against).
BASELINES = ("population", "universe", "short_pool")

# Everything a score depends on.  The snapshot test pins this dict and the
# spec section for SCORE_VERSION: a change without a new version fails it.
RULES: dict[str, Any] = {
    "score_version": SCORE_VERSION,
    "readings": "done ai_list_readings with list_kind=short, each session_date + prompt_version + role",
    "sessions": "worker.pipeline.taiwan_bar_dates after list_date; D is session 1",
    "closed_d": "premarket_score_v1: a confirmed closure is no_session, else wait",
    "market": "not scored (the hold list's ai_list_score_v1 scores the stance)",
    "stock_horizons": STOCK_HORIZONS,
    "open_hold": "premarket_score_v1 open_hold, every pick (levels passed or not)",
    "open_hold_excess": "pick open_hold return - population mean; excess_universe: - universe mean",
    "ai_levels": "display_levels_json (levels passed): tracking_v2 track_path on sessions 1..5 + settle(5); breakout at entry.low, pullback entry.low..high, invalid = stop, target_1",
    "ai_levels_horizon": LEVELS_HORIZON,
    "levels_sessions": LEVELS_SESSIONS,
    "levels_rules": TRACKING_RULES_V2,
    "time_exit": "comparable ai_levels with no target_1_hit or invalidated by session 5: first_trigger = time_exit (sold at session 5's close)",
    "ai_levels_missing": LEVELS_CHECK_FAILED,
    "rule_levels": "none (short picks have no rule_levels_json)",
    "basis": "list_date basis: pipeline._tracking_inputs factors, corporate_action_on_session kept, not excluded",
    "open_check": "ai_list_score_v1 open_check (D official raw open against level * factor)",
    "population": "premarket_score_v1 population (all stock/ipo with a D bar not suspended)",
    "universe": "short_pool_v1 universe on the list date: active stock/ipo, a volume on each of the last 20 TAIEX sessions to T, mean >= 5000 lots (candidate_pool.liquid_ids); members with a D bar not suspended, equal-weight open_hold",
    "universe_min_average_lots": UNIVERSE_MIN_AVERAGE_LOTS,
    "universe_sessions": UNIVERSE_SESSIONS,
    "short_pool": "every stock of the reading's input candidates (the short pool it read), matched by (exchange, symbol); members with a D bar not suspended, equal-weight open_hold; none -> no_pool",
    "excess": "ai list open_hold mean - each baseline mean (population, universe, short_pool)",
    "empty": "no comparable on a side -> null, empty_side",
    "write": "a horizon is written once its session exists, never rewritten",
    "cost_bps": ROUND_TRIP_TRANSACTION_COST_BPS,
    "slippage_bps": EXECUTION_SLIPPAGE_BPS,
    "groups": [
        "setup",
        "basis_primary",
        "basis",
        "confidence",
        "setup_confidence",
        "state",
    ],
    "group_win": "comparable ai_levels return > 0",
    "group_min_comparable": MIN_GROUP_COMPARABLE,
    "group_insufficient": "counts only: no fill rate, win rate, mean, median, trigger counts or time_exit share",
    "group_open_hold_min": "open_hold excess shown only with MIN_GROUP_COMPARABLE comparable holds",
    "overlap": "a short pick and a hold pick of the same session_date, role and symbol; open_hold t5 and each list's ai_levels mean; under MIN_GROUP_COMPARABLE counts only",
    "theme_days": "once 20 done champion short reading days are cumulated: days with checks_json.theme_over_limit non-empty, cumulative and the month",
    "theme_days_min": MIN_GROUP_COMPARABLE,
    "report_month": "a result counts in the month its horizon ends (stock open_hold.exit_date, overall end_date); cumulative = ended by the month's last day; reading days by session_date",
}


def _comparable(result: dict[str, Any] | None) -> bool:
    return bool(result) and result.get("status") == "comparable"


def with_time_exit(result: dict[str, Any]) -> dict[str, Any]:
    """A settled ``tracking_v2`` result with ``time_exit`` for a comparable
    hold that met neither the target nor the stop by session 5."""

    if _comparable(result) and result.get("first_trigger") is None:
        return {**result, "first_trigger": TIME_EXIT}
    return result


def with_excess(
    hold_result: dict[str, Any],
    population_mean: float | None,
    universe_mean: float | None,
) -> dict[str, Any]:
    """``hold_result`` with its excess over both populations."""

    value = (
        hold_result.get("return") if hold_result.get("status") == "comparable" else None
    )
    return {
        **hold_result,
        "excess": v1.difference(value, population_mean),
        "excess_universe": v1.difference(value, universe_mean),
    }


def summary(results: Iterable[dict[str, Any] | None]) -> dict[str, Any]:
    return v1.summary(results)


def overall_outcome(
    picks: Sequence[dict[str, Any]],
    baselines: dict[str, dict[str, Any]],
    *,
    pool_phase: str | None,
    levels: bool,
) -> dict[str, Any]:
    """One reading's picks against the three baselines, one horizon.

    ``baselines`` maps each of ``BASELINES`` to its summary (``mean`` None
    with a ``status`` when there is none).  ``levels``: this horizon reads
    ``ai_levels`` (``LEVELS_HORIZON``).
    """

    ai_hold = summary(row["open_hold"] for row in picks)
    comparisons = {}
    for key in BASELINES:
        value = v1.difference(ai_hold["mean"], baselines[key].get("mean"))
        comparisons[key] = {
            "value": value,
            "reason": None if value is not None else EMPTY_SIDE,
        }
    out: dict[str, Any] = {
        "pool_phase": pool_phase,
        **{key: baselines[key] for key in BASELINES},
        "ai_list": {"open_hold": ai_hold},
        "excess": comparisons,
        "counts": {
            "picks": len(picks),
            "levels_check_failed": sum(1 for row in picks if not row["levels_passed"]),
            "not_applicable": sum(1 for row in picks if hold.not_applicable(row)),
            "corporate_action_on_session": sum(
                1 for row in picks if row.get("corporate_action_on_session")
            ),
        },
    }
    if levels:
        levels_summary = summary(row.get("ai_levels") for row in picks)
        triggers = Counter(
            row["ai_levels"].get("first_trigger")
            for row in picks
            if _comparable(row.get("ai_levels"))
        )
        levels_summary["first_trigger"] = {
            trigger: triggers.get(trigger, 0) for trigger in TRIGGERS
        }
        out["ai_list"]["ai_levels"] = levels_summary
    return out


# --- the method groups ---------------------------------------------------------------


def group_stats(picks: Sequence[dict[str, dict[str, Any] | None]]) -> dict[str, Any]:
    """One method group: ``picks`` are ``{horizon: stock outcome}`` per pick.

    ``ai_levels`` is read at ``LEVELS_HORIZON``; under ``MIN_GROUP_COMPARABLE``
    comparable results the counts stay and the rates, mean, median, trigger
    counts and ``time_exit`` share are None.  The open_hold excess of a
    horizon (over each population) needs as many comparable holds.
    """

    out = hold.group_stats(
        picks,
        levels_horizon=LEVELS_HORIZON,
        horizons=STOCK_HORIZONS,
        triggers=TRIGGERS,
        min_comparable=MIN_GROUP_COMPARABLE,
    )
    enough = out["status"] != INSUFFICIENT_SAMPLE
    out["time_exit_rate"] = (
        out["first_trigger"][TIME_EXIT] / out["comparable"]
        if enough and out["comparable"]
        else None
    )
    for horizon in STOCK_HORIZONS:
        excess = [
            row["open_hold"]["excess_universe"]
            for row in (item.get(horizon) for item in picks)
            if row is not None and row["open_hold"].get("excess_universe") is not None
        ]
        out[f"open_hold_{horizon}_universe_n"] = len(excess)
        out[f"open_hold_{horizon}_universe_excess"] = (
            hold._mean(excess) if len(excess) >= MIN_GROUP_COMPARABLE else None
        )
    return out


def grouped(
    picks: Sequence[dict[str, dict[str, Any] | None]],
) -> dict[str, dict[str, dict[str, Any]]]:
    """``{group: {key: group_stats}}``, the hold list's groups and states."""

    return hold.grouped(picks, stats=group_stats)


# --- the report's cross-list parts -------------------------------------------------


def overlap(
    short_picks: dict[tuple, dict[str, dict[str, Any] | None]],
    hold_picks: dict[tuple, dict[str, dict[str, Any] | None]],
) -> dict[str, Any]:
    """Picks on both lists: ``{(session_date, role, symbol): {horizon: outcome}}``
    per list.

    ``n`` is the overlapping picks; ``open_hold_t5`` the mean T+5 D-open hold
    of the overlap (the same stock and day on both lists), the short-only and
    the hold-only picks; ``short_levels`` the short ``ai_levels`` (T+5) and
    ``hold_levels`` the hold ``ai_levels`` (T+20) of the overlap.  A mean of
    fewer than ``MIN_GROUP_COMPARABLE`` comparable results is None (its count
    stays).
    """

    both = sorted(set(short_picks) & set(hold_picks))

    def part(results: list[dict[str, Any] | None]) -> dict[str, Any]:
        values = [
            row["return"]
            for row in results
            if _comparable(row) and row.get("return") is not None
        ]
        enough = len(values) >= MIN_GROUP_COMPARABLE
        return {
            "comparable": len(values),
            "status": "sufficient" if enough else INSUFFICIENT_SAMPLE,
            "mean": hold._mean(values) if enough else None,
        }

    def hold_t5(picks, keys) -> list[dict[str, Any] | None]:
        return [(picks[key].get("t5") or {}).get("open_hold") for key in keys]

    def levels(picks, keys, horizon) -> list[dict[str, Any] | None]:
        return [(picks[key].get(horizon) or {}).get("ai_levels") for key in keys]

    short_only = [key for key in short_picks if key not in hold_picks]
    hold_only = [key for key in hold_picks if key not in short_picks]
    return {
        "n": len(both),
        "short_n": len(short_picks),
        "hold_n": len(hold_picks),
        "open_hold_t5": part(hold_t5(short_picks, both)),
        "short_only_open_hold_t5": part(hold_t5(short_picks, short_only)),
        "hold_only_open_hold_t5": part(hold_t5(hold_picks, hold_only)),
        "short_levels": part(levels(short_picks, both, LEVELS_HORIZON)),
        "hold_levels": part(levels(hold_picks, both, hold.LEVELS_HORIZON)),
    }


def theme_days(
    checks: dict[Any, Sequence[dict[str, Any]]], *, gated: bool = True
) -> dict[str, Any]:
    """Days with a theme over 2 picks; ``checks`` maps each done short reading
    day to its ``checks_json.theme_over_limit``.  ``gated``: under
    ``MIN_GROUP_COMPARABLE`` days, ``status`` is insufficient and only the
    day count is kept.  The report gates the cumulative days and, once they
    pass, lists the month ungated."""

    days = len(checks)
    if gated and days < MIN_GROUP_COMPARABLE:
        return {
            "days": days,
            "status": INSUFFICIENT_SAMPLE,
            "over": None,
            "themes": None,
        }
    over = [day for day, items in checks.items() if items]
    themes: Counter[str] = Counter()
    for items in checks.values():
        for name in dict.fromkeys(
            str(item.get("name") or item.get("group_id")) for item in items
        ):
            themes[name] += 1
    return {
        "days": days,
        "status": "sufficient",
        "over": len(over),
        "themes": dict(sorted(themes.items(), key=lambda item: (-item[1], item[0]))),
    }
