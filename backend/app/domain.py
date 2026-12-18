from __future__ import annotations

import json
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from numbers import Real
from typing import Any

from .tracking import TRACKING_RULES, TRACKING_RULES_V1, TRACKING_RULES_V2


# These dictionaries intentionally contain JSON primitives only.  They are the
# canonical definitions persisted by StrategyVersion.config_json once the
# worker is wired to the v1 evaluator.
MINIMUM_FIRST_TARGET_RISK_REWARD = 1.5

# Institutional-flow ratio formula identities.  v1 is the original canonical
# formula (net shares / TWD turnover); its numerator and denominator have
# different units, so it is retained here only as a traceable identity and is
# never evaluated.  v2 divides net shares by share volume, which makes the
# ratio dimensionless; the -0.003 ``gte`` threshold carries over unchanged.
INSTITUTIONAL_FLOW_FORMULA_V1 = "institutional-flow/v1-shares-per-twd-turnover"
INSTITUTIONAL_FLOW_FORMULA_V2 = "institutional-flow/v2-shares-per-share-volume"
INSTITUTIONAL_FLOW_FORMULA_VERSION = INSTITUTIONAL_FLOW_FORMULA_V2
INSTITUTIONAL_FLOW_FORMULAS: dict[str, dict[str, Any]] = {
    INSTITUTIONAL_FLOW_FORMULA_V1: {
        "status": "original_canonical_retained",
        "strategy_normalizer": "average_daily_turnover_20d",
        "hot_group_normalizer": "sum_turnover_20d",
        "numerator_unit": "shares",
        "denominator_unit": "twd",
        "dimensionless": False,
    },
    INSTITUTIONAL_FLOW_FORMULA_V2: {
        "status": "current",
        "strategy_normalizer": "average_daily_volume_20d",
        "hot_group_normalizer": "sum_volume_20d",
        "numerator_unit": "shares",
        "denominator_unit": "shares",
        "dimensionless": True,
    },
}

# ``Signal.confidence`` is a legacy compatibility field.  It is nullable and
# the v1 worker's fixed 0.75 was never a calibrated probability.  Keep the
# semantic marker in the existing JSON evidence so a new signal can be
# distinguished from historical rows without changing the canonical strategy
# version or migrating the table.
SIGNAL_CONFIDENCE_SEMANTICS_VERSION = "signal-confidence/v2"
LEGACY_SIGNAL_CONFIDENCE_SEMANTICS_VERSION = "signal-confidence/v1-fixed"
LEGACY_SIGNAL_CONFIDENCE_STRATEGIES = frozenset({"breakout_v1", "pullback_v1"})
LEGACY_SIGNAL_CONFIDENCE_STRATEGY_VERSION = "1.0.0"
SIGNAL_CONFIDENCE_SEMANTICS: dict[str, Any] = {
    "version": SIGNAL_CONFIDENCE_SEMANTICS_VERSION,
    "kind": "not_calibrated",
    "is_calibrated": False,
    "is_probability": False,
    "display_label_zh": "未校準；非預測勝率",
}
LEGACY_SIGNAL_CONFIDENCE_SEMANTICS: dict[str, Any] = {
    "version": LEGACY_SIGNAL_CONFIDENCE_SEMANTICS_VERSION,
    "kind": "legacy_fixed_value",
    "is_calibrated": False,
    "is_probability": False,
    "display_label_zh": "舊版固定規則值（未經機率校準；非勝率）",
}
UNKNOWN_SIGNAL_CONFIDENCE_SEMANTICS: dict[str, Any] = {
    "version": SIGNAL_CONFIDENCE_SEMANTICS_VERSION,
    "kind": "unknown_numeric",
    "is_calibrated": False,
    "is_probability": False,
    "display_label_zh": "未校準；非預測勝率",
}


def signal_confidence_semantics(
    confidence: object,
    evidence: Mapping[str, object] | None = None,
    *,
    strategy_name: str | None = None,
    strategy_version: str | None = None,
) -> dict[str, Any]:
    """Return an explicit, non-probability interpretation for a signal value.

    Existing rows may have a numeric legacy value but no semantic marker.  A
    legacy fixed value is recognised only when the value, strategy allowlist,
    and canonical strategy version all match.  Marker contents are not
    trusted for public semantics because old evidence may be incomplete or
    malformed.
    """

    if isinstance(evidence, Mapping):
        if strategy_name is None and isinstance(evidence.get("strategy"), str):
            strategy_name = evidence["strategy"]
        if strategy_version is None and isinstance(
            evidence.get("strategy_version"), str
        ):
            strategy_version = evidence["strategy_version"]
    legacy_fixed = (
        isinstance(confidence, Real)
        and not isinstance(confidence, bool)
        and math.isfinite(float(confidence))
        and float(confidence) == 0.75
        and strategy_name in LEGACY_SIGNAL_CONFIDENCE_STRATEGIES
        and strategy_version == LEGACY_SIGNAL_CONFIDENCE_STRATEGY_VERSION
    )
    if legacy_fixed:
        return dict(LEGACY_SIGNAL_CONFIDENCE_SEMANTICS)
    return dict(
        SIGNAL_CONFIDENCE_SEMANTICS
        if confidence is None
        else UNKNOWN_SIGNAL_CONFIDENCE_SEMANTICS
    )


ETF_CATEGORIES = frozenset(
    {
        "broad_market",
        "dividend",
        "sector",
        "thematic",
        "bond",
        "commodity",
        "leveraged",
        "inverse",
    }
)

# All recognised ETF categories remain eligible for collection, classification,
# and the separate hot-group ETF leaderboard.  The three non-equity profiles
# below are intentionally excluded only from the general stock-style signal
# strategies until dedicated strategy versions are approved.
ACTIONABLE_ETF_CATEGORIES = frozenset(
    {
        "broad_market",
        "dividend",
        "sector",
        "thematic",
        "commodity",
    }
)
NON_ACTIONABLE_ETF_CATEGORIES = frozenset({"bond", "leveraged", "inverse"})


GROUP_SCORE_WEIGHTS: dict[str, float] = {
    "relative_return": 0.35,
    "breadth": 0.25,
    "volume_strength": 0.15,
    "institutional_flow": 0.15,
    "catalyst": 0.10,
}


# 1.0.0 required every member (not every eligible member) to have a 5-day
# flow and treated a member absent from the day's official institutional file
# as missing.  1.1.0 changes only that coverage rule (docs/spec/hot_group.md);
# score rows it overwrites are archived first (group_daily_score_archive).
# 1.2.0 (#453) decides the catalyst from the dated MOPS event coverage: a
# fully answered 20-session window gives a value (0 without events); any
# unanswered session leaves it null, events or not.  1.1.0 returned null for
# no events and a value for any event, whatever the coverage.
# 1.3.0 (#474) keeps that coverage rule and replaces the capped event count
# (3 events saturated most groups once the dated lists filled the window) with
# the board percentile of the weighted share of eligible members with events.
HOT_GROUP_LEGACY_VERSION = "1.0.0"
HOT_GROUP_VERSION = "1.3.0"
# Chip-row sources written by the official institutional parsers; a row
# without one of them carries only margin data.
OFFICIAL_INSTITUTIONAL_CHIP_SOURCES: dict[str, str] = {
    "TWSE": "twse_t86",
    "TPEx": "tpex_3insti",
}
# Chip-row sources written by the official margin parsers (Issue #395).
OFFICIAL_MARGIN_CHIP_SOURCES: dict[str, str] = {
    "TWSE": "twse_margin",
    "TPEx": "tpex_margin",
}

HOT_GROUP_CONFIG: dict[str, Any] = {
    "name": "hot_group_v1",
    "version": HOT_GROUP_VERSION,
    "schema_version": "hot-group-config/v1",
    "kind": "group_ranking",
    "score_scale": {"minimum": 0.0, "maximum": 100.0},
    "weights": GROUP_SCORE_WEIGHTS,
    "benchmark": {
        "id": "TAIEX",
        "price_field": "adj_close",
        "return_formula": "adj_close[t] / adj_close[t-window] - 1",
    },
    "windows_trading_days": {"one_day": 1, "five_day": 5, "twenty_day": 20},
    "membership": {
        "minimum_eligible_members": 3,
        "effective_on_score_date": "valid_from_lte_score_date_and_(valid_to_is_null_or_valid_to_gte_score_date)",
        "exclude_members_without_required_history": True,
    },
    "leaderboards": {
        "equity": {
            "instrument_types": ["stock", "ipo"],
            "benchmark_id": "TAIEX",
        },
        "etf": {
            "instrument_types": ["etf"],
            "benchmark_id": "TAIEX",
            "separate_from_equity": True,
            "partition_by": "etf_category",
            "collect_and_classify_all_categories": True,
            "included_categories": sorted(ETF_CATEGORIES),
        },
    },
    "components": {
        "relative_return": {
            "weight": 0.35,
            "value_range": [0.0, 1.0],
            "formula": {
                "operation": "cross_sectional_percentile_of_weighted_sum",
                "member_aggregation": "equal_weight_mean",
                "terms": [
                    {
                        "weight": 0.20,
                        "metric": "group_return_minus_benchmark_return",
                        "window_trading_days": 1,
                    },
                    {
                        "weight": 0.30,
                        "metric": "group_return_minus_benchmark_return",
                        "window_trading_days": 5,
                    },
                    {
                        "weight": 0.50,
                        "metric": "group_return_minus_benchmark_return",
                        "window_trading_days": 20,
                    },
                ],
            },
        },
        "breadth": {
            "weight": 0.25,
            "value_range": [0.0, 1.0],
            "formula": {
                "operation": "weighted_mean",
                "member_aggregation": "share_of_members_with_positive_excess_return",
                "terms": [
                    {"weight": 0.20, "window_trading_days": 1},
                    {"weight": 0.30, "window_trading_days": 5},
                    {"weight": 0.50, "window_trading_days": 20},
                ],
            },
        },
        "volume_strength": {
            "weight": 0.15,
            "value_range": [0.0, 1.0],
            "formula": {
                "operation": "cross_sectional_percentile_of_weighted_sum",
                "member_aggregation": "median",
                "terms": [
                    {
                        "weight": 0.50,
                        "metric": "volume_1d / mean(volume_prior_20d)",
                        "signal_window_trading_days": 1,
                        "baseline_window_trading_days": 20,
                    },
                    {
                        "weight": 0.50,
                        "metric": "mean(volume_5d) / mean(volume_prior_20d)",
                        "signal_window_trading_days": 5,
                        "baseline_window_trading_days": 20,
                    },
                ],
            },
        },
        "institutional_flow": {
            "weight": 0.15,
            "value_range": [0.0, 1.0],
            "formula": {
                "operation": "cross_sectional_percentile",
                "metric": "sum(foreign_buy + trust_buy + dealer_buy, 5d) / sum(volume, 20d)",
                "formula_version": INSTITUTIONAL_FLOW_FORMULA_VERSION,
                "flow_window_trading_days": 5,
                "flow_unit": "shares",
                "denominator_window_trading_days": 20,
                "denominator_window_basis": "inclusive_signal_day",
                "denominator_unit": "shares",
            },
            "coverage": {
                "member_base": "eligible_members",
                "required_ratio": 1.0,
                "member_aggregation": "sum_over_eligible_members",
                # A member with a positive-volume bar that is absent from that
                # day's received official file had no institutional trade.
                "absent_from_official_file": "net_zero_with_evidence",
                "official_file_evidence": (
                    "same_exchange_same_day_chip_row_from_official_institutional_source"
                    "_linked_to_raw_payload_of_that_endpoint_and_date"
                ),
                "official_sources": OFFICIAL_INSTITUTIONAL_CHIP_SOURCES,
                "official_file_missing": "member_flow_unavailable",
                "official_row_with_null_component": "member_flow_unavailable",
                "applies_to": "hot_group_only",
            },
        },
        "catalyst": {
            "weight": 0.10,
            "value_range": [0.0, 1.0],
            "formula": {
                "operation": "weighted_share_of_eligible_members_with_verified_events",
                "terms": [
                    {"weight": 0.50, "window_trading_days": 1},
                    {"weight": 0.30, "window_trading_days": 5},
                    {"weight": 0.20, "window_trading_days": 20},
                ],
                "normalization": {
                    "method": "same_board_percentile",
                    "no_events": 0.0,
                    "single_value_with_events": 0.5,
                },
                "accepted_source_types": [
                    "mops_material_information",
                    "twse_tpex_official_announcement",
                    "issuer_filing",
                ],
            },
            "coverage": {
                "source": "worker.mops_events.event_coverage_states",
                "window": "twenty_benchmark_sessions_ending_score_date",
                "answered_states": ["empty", "verified"],
                "complete_window_without_events": 0.0,
                "any_unanswered_session": "component_null",
            },
            "missing_value": None,
            "missing_policy": "component_null_and_data_quality_partial",
        },
    },
    "missing_data": {
        "component_value": None,
        "score_policy": "renormalize_available_component_weights",
        "minimum_available_weight": 0.90,
        "quality_complete_only_if_all_components_present": True,
        "quality_when_catalyst_missing": "partial",
        "do_not_substitute_neutral_catalyst_score": True,
    },
}


# Daily candidate ranking (docs/spec/candidate_score.md).
# The score only orders signals the strategies already judged conditional; it
# never changes a strategy decision and is not a win rate or expected return.
# Any change to these dictionaries requires a new version: stored candidates
# keep the version and a snapshot of the configuration they were scored with.
# They are kept out of the canonical strategy snapshots (app.strategies),
# which identify strategy rows.  CANDIDATE_SCORE is the current version.
# The pool lists its strategies by name: a strategy added to the registry
# enters the candidate list only with a new score version.
CANDIDATE_SCORE_VERSION = "candidate_score_v7"
# Prompt version of the candidate LLM notes (worker.candidate_notes); the
# API shows this version first.
CANDIDATE_NOTE_PROMPT_VERSION = "candidate_notes_v1"
CANDIDATE_SCORE_V1: dict[str, Any] = {
    "name": "candidate_score_v1",
    "schema_version": "candidate-score-config/v1",
    "purpose": "ranking_only_not_win_rate_or_expected_return",
    "percentile": "mid_rank_same_day:(less+(equal-1)/2)/(n-1);single_value=0.5",
    "pool": {
        "strategies": ["breakout_v1", "pullback_v1"],
        "signal_namespace": "analysis",
        # Judged actionable (conditional) by analyze on T.  evaluate later
        # moves the status (active, target_1_hit, ...) but never this flag, so
        # recomputing an old date sees the same pool.  Rows without the flag
        # fall back to the statuses only a conditional signal can reach.
        "actionable_on_signal_date": "rule_evidence_json.actionable_is_true",
        "legacy_actionable_statuses": [
            "conditional",
            "active",
            "target_1_hit",
            "target_2_hit",
            "invalidated",
            "incomparable",
        ],
        "instrument_types": ["stock", "ipo"],
        "require_valid_levels": True,
        "one_row_per_instrument": "highest_total_then_breakout",
    },
    "weights": {
        "technical": 0.35,
        "chips": 0.30,
        "group": 0.20,
        "news_sentiment": 0.15,
    },
    "components": {
        "technical": {
            "population": "same_day_same_strategy_pool",
            "items": {
                "volume_ratio": {
                    "weight": 0.5,
                    "formula": "volume[T]/mean(volume[T-20:T-1])",
                    "better": {"breakout_v1": "higher", "pullback_v1": "lower"},
                },
                "distance": {
                    "weight": 0.5,
                    "formula": {
                        "breakout_v1": "close[T]/max(high[T-20:T-1])-1",
                        "pullback_v1": "abs(close[T]/MA20[T]-1)",
                    },
                    "better": "lower",
                },
                # risk_levels sets every target at 1.6R, so RR has no ranking
                # power today; it is reported but carries no weight.
                "risk_reward": {
                    "weight": 0.0,
                    "formula": "(target_1-entry)/(entry-invalid)",
                    "better": "higher",
                },
            },
        },
        "chips": {
            "population": "same_day_market_stock_and_ipo",
            "items": {
                "institutional_flow_5d": {
                    "weight": 0.4,
                    "formula": "sum(foreign+trust+dealer,5d)/mean(volume,20d)",
                    "better": "higher",
                },
                "institutional_flow_20d": {
                    "weight": 0.3,
                    "formula": "sum(foreign+trust+dealer,20d)/mean(volume,20d)",
                    "better": "higher",
                },
                "margin_change_5d": {
                    "weight": 0.3,
                    "formula": "(margin_balance[T]-margin_balance[T-5])/abs(margin_balance[T-5])",
                    "better": "lower",
                },
            },
        },
        "news_sentiment": {
            "population": "same_day_market_stock_and_ipo",
            "inference": True,
            "window_calendar_days": 3,
            "llm_prompt_version": "news_v1",
            "direction_values": {"positive": 1, "negative": -1, "mixed": 0},
            "ignored_directions": ["unknown"],
            "no_linked_news": "valid_zero_when_news_collection_succeeded_in_window",
            "better": "higher",
        },
        "group": {
            "population": "board_percentile_not_cross_stock",
            "boards": ["industry", "theme"],
            "formula": "max(1-(rank-1)/(ranked_groups_on_board-1));single_group=0.5",
            "qualification": "complete_quality_eligible_members_gte_3_ranked_on_T",
        },
    },
    "minimum_weight_coverage": 0.65,
    "required_components": ["technical"],
    "list_size": {"maximum": 20, "minimum_target": 10},
    "max_reasons": 4,
    "tie_break": [
        "total_desc",
        "technical_desc",
        "chips_desc",
        "exchange_asc",
        "symbol_asc",
    ],
}
# candidate_score_v2 (#262): candidate_score_v1 with the news direction read
# from the news_v2 prompt, the news LLM's version from then on.
CANDIDATE_SCORE_V2: dict[str, Any] = json.loads(json.dumps(CANDIDATE_SCORE_V1))
CANDIDATE_SCORE_V2["name"] = "candidate_score_v2"
CANDIDATE_SCORE_V2["components"]["news_sentiment"]["llm_prompt_version"] = "news_v2"


# candidate_score_v3 (#392): candidate_score_v2 whose pool is breakout_v2 and
# pullback_v2, the strategies that replaced breakout_v1 and pullback_v1 (a
# non-margin security's margin condition is not applicable).  Only the
# strategy names change; v2's runs keep their v1 pool.
def _renamed_strategies(
    config: dict[str, Any], name: str, renames: Mapping[str, str]
) -> dict[str, Any]:
    """``config`` under ``name`` whose pool and technical items use ``renames``."""

    result: dict[str, Any] = json.loads(json.dumps(config))
    result["name"] = name
    result["pool"]["strategies"] = [
        renames[strategy] for strategy in config["pool"]["strategies"]
    ]
    for item in ("volume_ratio", "distance"):
        technical = result["components"]["technical"]["items"][item]
        for key in ("better", "formula"):
            if isinstance(technical[key], dict):
                technical[key] = {
                    renames[strategy]: value
                    for strategy, value in technical[key].items()
                }
    return result


CANDIDATE_SCORE_V3: dict[str, Any] = _renamed_strategies(
    CANDIDATE_SCORE_V2,
    "candidate_score_v3",
    {"breakout_v1": "breakout_v2", "pullback_v1": "pullback_v2"},
)
# candidate_score_v4 (#413): candidate_score_v3 with the news direction read
# from the news_v3 prompt (theme candidates checked against the source), the
# news LLM's version from then on.  Only the name and the prompt change.
CANDIDATE_SCORE_V4: dict[str, Any] = json.loads(json.dumps(CANDIDATE_SCORE_V3))
CANDIDATE_SCORE_V4["name"] = "candidate_score_v4"
CANDIDATE_SCORE_V4["components"]["news_sentiment"]["llm_prompt_version"] = "news_v3"
# candidate_score_v5 (#404): candidate_score_v4 whose pool is breakout_v3 and
# pullback_v3, the strategies that replaced breakout_v2 and pullback_v2 (a
# zero margin base is judged by its balances).  Only the strategy names
# change; v4's runs keep their v2 pool.
CANDIDATE_SCORE_V5: dict[str, Any] = _renamed_strategies(
    CANDIDATE_SCORE_V4,
    "candidate_score_v5",
    {"breakout_v2": "breakout_v3", "pullback_v2": "pullback_v3"},
)
# candidate_score_v6 (#490): candidate_score_v5 whose pool drops a stock whose
# 20-session average volume on T is below 1,000 lots (app.liquidity), before
# scoring, so the technical percentiles rank the liquid signals only.  The
# floor lives here only: changing it is a new score version, never a strategy
# version.  Only the name and the pool's liquidity block change.
CANDIDATE_SCORE_V6: dict[str, Any] = json.loads(json.dumps(CANDIDATE_SCORE_V5))
CANDIDATE_SCORE_V6["name"] = "candidate_score_v6"
CANDIDATE_SCORE_V6["pool"]["liquidity"] = {
    "metric": "average_volume_lots_20d",
    "minimum_lots": 1000,
    "shares_per_lot": 1000,
    "window_sessions": 20,
    "sessions": "verified_taiex_sessions_to_T_inclusive",
    "suspended_session": "skipped_not_counted",
    "no_trade_day": "zero_lots_from_official_no_trade_row",
    "missing_session_or_volume": "excluded_liquidity_data_missing",
    "below_minimum": "excluded_low_volume",
}
# candidate_score_v7 (#580): candidate_score_v6 whose pool is breakout_v3 and
# pullback_v4, the pullback whose RR is read at the entry zone's midpoint, so
# the pool's RR >= 1.5 (validate_signal_levels) judges that RR.  Only the
# strategy names change; the RR item keeps no weight.  v6's runs keep their
# v3 pool.
CANDIDATE_SCORE_V7: dict[str, Any] = _renamed_strategies(
    CANDIDATE_SCORE_V6,
    "candidate_score_v7",
    {"breakout_v3": "breakout_v3", "pullback_v3": "pullback_v4"},
)
CANDIDATE_SCORE = CANDIDATE_SCORE_V7
# The run versions the pages read, current first (#407 review M3): a date
# without a run of a version shows its run of the next one in this list, so
# the dates before #580 show candidate_score_v6, those before #490
# candidate_score_v5, those before #404
# candidate_score_v4, those before #413 candidate_score_v3 and those before
# #392 candidate_score_v2 (as their signals show the strategy versions of
# their day); one date never reads two versions (app.candidate_runs).
CANDIDATE_SCORE_READ_VERSIONS: tuple[str, ...] = (
    CANDIDATE_SCORE_V7["name"],
    CANDIDATE_SCORE_V6["name"],
    CANDIDATE_SCORE_V5["name"],
    CANDIDATE_SCORE_V4["name"],
    CANDIDATE_SCORE_V3["name"],
    CANDIDATE_SCORE_V2["name"],
)


def weighted_available_mean(
    values: Mapping[str, float | None],
    weights: Mapping[str, float],
) -> tuple[float | None, float]:
    """Weighted mean over the finite values only, and the weight they cover.

    Missing inputs are neither zero nor imputed: the remaining weights are
    renormalized and the covered weight is returned so callers can apply a
    floor.  Zero-weight items never contribute.
    """

    usable = {
        key: float(values[key])
        for key in weights
        if weights[key] > 0 and _finite(values.get(key))
    }
    coverage = sum(weights[key] for key in usable)
    if coverage <= 0:
        return None, 0.0
    return sum(usable[key] * weights[key] for key in usable) / coverage, coverage


@dataclass(frozen=True)
class ValidationResult:
    valid: bool
    errors: tuple[str, ...] = ()


@dataclass(frozen=True)
class RuleEvaluation:
    """Outcome of a fail-closed pure strategy-rule evaluation."""

    passed: bool
    state: str
    reasons: tuple[str, ...] = ()


SIGNAL_STATUS_TRANSITIONS: dict[str, frozenset[str]] = {
    "observation": frozenset(
        {"conditional", "data_incomplete", "invalid_levels", "expired"}
    ),
    "conditional": frozenset(
        {"active", "data_incomplete", "invalid_levels", "expired"}
    ),
    "active": frozenset(
        {"target_1_hit", "target_2_hit", "invalidated", "expired", "incomparable"}
    ),
    "target_1_hit": frozenset(
        {"target_2_hit", "invalidated", "expired", "incomparable"}
    ),
    "target_2_hit": frozenset({"settled"}),
    # A recomputation under tracking_v2 can find that a fill was never taken
    # (the fill session opened beyond the invalid price or the target, #444),
    # so an invalidated or incomparable signal may still end as expired.
    "invalidated": frozenset({"settled", "expired"}),
    "expired": frozenset({"settled"}),
    "incomparable": frozenset({"settled", "expired"}),
    "data_incomplete": frozenset({"observation", "expired"}),
    "invalid_levels": frozenset({"observation", "expired"}),
    "settled": frozenset(),
}

# Signal columns behind each public level key, per entry type.  The entry
# type is the shape of the stored levels (validate_signal_levels), shared by
# every strategy that declares it.
ENTRY_LEVEL_FIELDS: dict[str, dict[str, str]] = {
    "breakout": {
        "trigger_price": "breakout_price",
        "invalid_price": "invalid_price",
        "target_1": "target_1",
        "target_2": "target_2",
    },
    "pullback": {
        "trigger_price": "reference_entry",
        "entry_low": "pullback_low",
        "entry_high": "pullback_high",
        "invalid_price": "invalid_price",
        "target_1": "target_1",
        "target_2": "target_2",
    },
}
# Public level keys a conditional signal of the entry type must carry.
ENTRY_REQUIRED_LEVELS: dict[str, tuple[str, ...]] = {
    "breakout": ("trigger_price", "invalid_price", "target_1"),
    "pullback": ("entry_low", "entry_high", "invalid_price", "target_1"),
}
VALID_ENTRY_TYPES = frozenset(ENTRY_LEVEL_FIELDS)
VALID_INSTRUMENT_TYPES = frozenset({"stock", "etf", "ipo"})
# Market-level series, not securities (Issue #552): the TAIEX and TPEx indexes,
# the TX futures near month and the US indexes (Issue #547).  Never in the
# stock list, counts or scope.
NON_SECURITY_TYPES = frozenset({"index", "futures"})
# ``Instrument.market`` of every Taiwan instrument (stocks, ETFs, TAIEX, TPEX,
# TX).  A bar of another market (the US indexes, Issue #547) is not a Taiwan
# session: session lists and coverage read only this market's bars.
TAIWAN_MARKET = "TW"


@dataclass(frozen=True)
class UsIndex:
    """One display-only US index (Issues #547, #568) and its FinMind data_id."""

    symbol: str
    series_id: str
    name: str
    # The index owner's copyright notice, kept verbatim (shown on the page).
    copyright: str


# The ``US`` exchange's index instruments, in the market page's order.  The
# notices are the index owners' (as FRED's series pages gave them, #547); the
# series ids are FinMind's USStockPrice data_id (#568 decision 6729065016).
US_INDEX_EXCHANGE = "US"
US_INDEXES: tuple[UsIndex, ...] = (
    UsIndex(
        "SPX",
        "^GSPC",
        "S&P 500",
        "Copyright © 2016, S&P Dow Jones Indices LLC. All rights reserved.",
    ),
    UsIndex(
        "IXIC",
        "^IXIC",
        "NASDAQ 綜合指數",
        "Copyright © 2016, NASDAQ OMX Group, Inc.",
    ),
    UsIndex(
        "DJI",
        "^DJI",
        "道瓊工業指數",
        "Copyright © 2016, S&P Dow Jones Indices LLC. All rights reserved.",
    ),
    UsIndex("SOX", "^SOX", "費城半導體指數", "Copyright © 2025, NASDAQ, Inc."),
)
# The groups whose candidate rows show a US index's overnight change on the
# today page (#681 decision 6869771833; DATA_SOURCES 美股指數): only the PHLX
# Semiconductor index, for the official 半導體 industry
# (``app.taxonomy.canonical_group_id("industry", "Semiconductor")``) and the
# themes 半導體設備, CoWoS 先進封裝 and 記憶體 (themes_v1).  Display only.
US_INDEX_GROUP_LINKS: dict[str, frozenset[str]] = {
    "SOX": frozenset(
        {
            "official-industry-1858340d045a575f",
            "theme-semiconductor-equipment",
            "theme-cowos",
            "theme-memory",
        }
    ),
}
# The data_quality rows index-bars us-collect writes per series and Taipei day.
US_INDEX_QUALITY_ENTITY = "us_index_series"


def _finite(value: object) -> bool:
    """Return whether *value* is a real, non-boolean, finite number."""

    if type(value) is float:  # same answer, without the slower ABC check
        return math.isfinite(value)
    return (
        isinstance(value, Real)
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _positive(value: object) -> bool:
    return _finite(value) and float(value) > 0.0


def validate_signal_levels(
    *,
    entry_type: str,
    reference_entry: float | None,
    breakout_price: float | None,
    invalid_price: float | None,
    target_1: float | None,
    target_2: float | None,
    minimum_first_target_risk_reward: float = MINIMUM_FIRST_TARGET_RISK_REWARD,
) -> ValidationResult:
    """Validate price levels before a signal can enter the lifecycle.

    ``breakout`` uses ``breakout_price`` as the entry basis; ``pullback`` uses
    ``reference_entry``.  The first target must reward at least 1.5 units for
    every unit between entry and invalidation unless a versioned configuration
    supplies another positive finite threshold.
    """

    errors: list[str] = []
    if entry_type not in VALID_ENTRY_TYPES:
        errors.append("unsupported_entry_type")
        entry: float | None = None
    else:
        raw_entry = breakout_price if entry_type == "breakout" else reference_entry
        entry = float(raw_entry) if _positive(raw_entry) else None
        if entry is None:
            errors.append("entry_price_must_be_finite_and_positive")

    invalid = float(invalid_price) if _positive(invalid_price) else None
    if invalid is None:
        errors.append("invalid_price_must_be_finite_and_positive")
    elif entry is not None and invalid >= entry:
        errors.append("invalid_price_must_be_below_entry")

    first_target = float(target_1) if _positive(target_1) else None
    if first_target is None:
        errors.append("target_1_must_be_finite_and_positive")
    elif entry is not None and first_target <= entry:
        errors.append("target_1_must_exceed_entry")

    if target_2 is not None:
        second_target = float(target_2) if _positive(target_2) else None
        if second_target is None:
            errors.append("target_2_must_be_finite_and_positive_when_present")
        elif first_target is not None and second_target <= first_target:
            errors.append("target_2_must_exceed_target_1")

    if (
        not _finite(minimum_first_target_risk_reward)
        or float(minimum_first_target_risk_reward) <= 0
    ):
        errors.append("minimum_first_target_risk_reward_must_be_finite_and_positive")
    elif (
        entry is not None
        and invalid is not None
        and first_target is not None
        and invalid < entry < first_target
    ):
        risk_reward = (first_target - entry) / (entry - invalid)
        if risk_reward < float(minimum_first_target_risk_reward):
            errors.append("target_1_risk_reward_below_minimum")

    return ValidationResult(valid=not errors, errors=tuple(errors))


def validate_signal_status_transition(
    current_status: str, next_status: str
) -> ValidationResult:
    """Accept only declared, forward signal-lifecycle transitions.

    Idempotent transitions are accepted so a retry can safely persist a state
    already written by an earlier worker run.
    """

    if current_status not in SIGNAL_STATUS_TRANSITIONS:
        return ValidationResult(False, ("unsupported_current_status",))
    if next_status not in SIGNAL_STATUS_TRANSITIONS:
        return ValidationResult(False, ("unsupported_next_status",))
    if (
        current_status == next_status
        or next_status in SIGNAL_STATUS_TRANSITIONS[current_status]
    ):
        return ValidationResult(True)
    return ValidationResult(False, ("illegal_signal_status_transition",))


# Observation price levels (docs/spec/strategy_levels.md, worker.strategy_levels):
# from the data known after T's close, the close and volume the next session
# needs for each strategy to pass.  A change to the formulas or to the tick
# ladder (app.strategies.levels.TICK_LADDERS, STOCK_LADDER_2027, its date
# STOCK_LADDER_2027_FROM and its exchanges) needs a new version; the rows of an
# older version stay as they are.  v2 (#925): the ladder follows the next
# session's date and exchange.  v3 (#927): TPEx stocks move to the new ladder
# on the same date as TWSE.
STRATEGY_LEVELS_VERSION = "strategy_levels_v3"
STRATEGY_LEVEL_AVAILABILITY = (
    "levels",
    "trend_unreachable",
    "data_incomplete",
    "not_applicable",
    "suspended",
)


# User tracking plans (docs/spec/tracking.md 使用者追蹤計畫).  pending may jump straight to an
# outcome: a fill and its exit can happen in the same session, and a run that
# follows missed daily runs can see a fill and the end of the window at once.
# Each plan version keeps its own tracking rules (app.tracking), so a
# plan_tracking_v1 plan is still updated with tracking_v1 and never rewritten
# by the newer rules (#444).  New plans are stamped with the version of the
# current rules (app.tracking.TRACKING_RULES), so the two cannot drift.
PLAN_TRACKING_RULES = {
    "plan_tracking_v1": TRACKING_RULES_V1,
    "plan_tracking_v2": TRACKING_RULES_V2,
}
PLAN_TRACKING_VERSION = next(
    version for version, rules in PLAN_TRACKING_RULES.items() if rules == TRACKING_RULES
)
PLAN_OPEN_STATUSES = frozenset({"pending", "triggered"})
PLAN_STATUS_TRANSITIONS: dict[str, frozenset[str]] = {
    "pending": frozenset(
        {
            "triggered",
            "target_hit",
            "invalidated",
            "incomparable",
            "expired",
            "closed",
            "not_entered",
            "cancelled",
        }
    ),
    "triggered": frozenset(
        {"target_hit", "invalidated", "incomparable", "closed", "cancelled"}
    ),
    "target_hit": frozenset(),
    "invalidated": frozenset(),
    "incomparable": frozenset(),
    "expired": frozenset(),
    "closed": frozenset(),
    "not_entered": frozenset(),
    "cancelled": frozenset(),
}


def validate_plan_status_transition(
    current_status: str, next_status: str
) -> ValidationResult:
    """Accept only declared plan transitions; staying in a status is always fine."""

    if current_status not in PLAN_STATUS_TRANSITIONS:
        return ValidationResult(False, ("unsupported_current_status",))
    if next_status not in PLAN_STATUS_TRANSITIONS:
        return ValidationResult(False, ("unsupported_next_status",))
    if (
        current_status == next_status
        or next_status in PLAN_STATUS_TRANSITIONS[current_status]
    ):
        return ValidationResult(True)
    return ValidationResult(False, ("illegal_plan_status_transition",))


def clamp01(value: float | None, default: float | None = None) -> float | None:
    if not _finite(value):
        return default
    return max(0.0, min(1.0, float(value)))


def group_score_quality(values: Mapping[str, float | None]) -> str:
    """Classify a group score without pretending a missing catalyst is neutral."""

    available_weight = sum(
        GROUP_SCORE_WEIGHTS[key]
        for key in GROUP_SCORE_WEIGHTS
        if _finite(values.get(key))
    )
    minimum_available_weight = float(
        HOT_GROUP_CONFIG["missing_data"]["minimum_available_weight"]
    )
    if available_weight + 1e-12 < minimum_available_weight:
        return "insufficient_data"
    if available_weight < 1.0 - 1e-12:
        return "partial"
    return "complete"


def calculate_group_score(values: Mapping[str, float | None]) -> float | None:
    """Calculate a 0–100 hot-group score using only available, finite inputs.

    Scores with a missing catalyst are allowed at 90% available weight and are
    marked ``partial`` by :func:`group_score_quality`; no neutral catalyst is
    injected.  Below the configured available-weight floor, no score is
    returned.
    """

    usable = {
        key: clamp01(values.get(key))
        for key in GROUP_SCORE_WEIGHTS
        if _finite(values.get(key))
    }
    if group_score_quality(values) == "insufficient_data":
        return None
    weight_total = sum(GROUP_SCORE_WEIGHTS[key] for key in usable)
    return round(
        sum(usable[key] * GROUP_SCORE_WEIGHTS[key] for key in usable)
        / weight_total
        * 100,
        2,
    )


def instrument_eligibility(
    instrument_type: str,
    bar_count: int,
    etf_category: str | None = None,
) -> tuple[bool, str | None]:
    """Validate classification, ETF policy, and IPO 20/60-day guardrails.

    Every recognised ETF remains collectable and rankable in ``hot_group_v1``.
    ``bond``, ``leveraged``, and ``inverse`` are only excluded from the
    actionable signals of the registered rule strategies (app.strategies).
    """

    if instrument_type not in VALID_INSTRUMENT_TYPES:
        return False, "unsupported_instrument_type"
    if not isinstance(bar_count, int) or isinstance(bar_count, bool) or bar_count < 0:
        return False, "bar_count_must_be_a_non_negative_integer"
    if instrument_type == "etf":
        if etf_category not in ETF_CATEGORIES:
            return False, "unsupported_or_missing_etf_category"
        if etf_category in NON_ACTIONABLE_ETF_CATEGORIES:
            return (
                False,
                f"etf_category_excluded_from_actionable_signals:{etf_category}",
            )
    if instrument_type != "etf" and etf_category is not None:
        return False, "etf_category_is_only_valid_for_etf"
    if instrument_type == "ipo":
        if bar_count < 20:
            return False, "ipo_history_under_20_bars"
        if bar_count < 60:
            return False, "ipo_observation_only_under_60_bars"
    return True, None


def moving_average(values: Iterable[float], window: int) -> float | None:
    if not isinstance(window, int) or isinstance(window, bool) or window <= 0:
        return None
    data = list(values)
    if len(data) < window or not all(_finite(value) for value in data[-window:]):
        return None
    return sum(float(value) for value in data[-window:]) / window
