from __future__ import annotations

import base64
import binascii
import json
import logging
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)
from sqlalchemy import (
    JSON,
    String,
    and_,
    case,
    cast,
    desc,
    func,
    literal_column,
    or_,
    select,
)
from sqlalchemy.orm import Session, defer

from .action_tier_store import read_action_tier_rows
from .chip_provenance import GroupProvenance, stored_groups
from .clock import utcnow
from .config import (
    API_PREFIX,
    DEFAULT_CORS_ORIGINS,
    MAX_GROUP_CANDIDATES,
    OFFICIAL_MAX_BACKFILL_DAYS,
    stocks_batch_enabled,
)
from .candidate_view import (
    DEFAULT_LIMIT as CANDIDATES_DEFAULT_LIMIT,
    MAX_LIMIT as CANDIDATES_MAX_LIMIT,
)
from .candidate_pool import candidate_pool as stored_candidate_pool
from .ai_list import view as ai_list_view
from .ai_list_trace import DEFAULT_DAYS as AI_LIST_TRACE_DAYS
from .ai_list_trace import MAX_DAYS as AI_LIST_TRACE_MAX_DAYS
from .ai_list_trace import trace as ai_list_trace_view
from .premarket_ai import view as premarket_ai_view
from .candidate_runs import read_run as read_candidate_run
from .candidate_view import (
    candidate_for_instrument,
    candidate_list,
    liquidity_exclusions,
)
from .compare import build_comparison, parse_stock_keys
from .coverage import SESSION_CACHE_OPT_IN, has_backfill_manifest
from . import perf_timing, perf_trend
from .db import SessionLocal
from .domain import (
    CANDIDATE_SCORE,
    ETF_CATEGORIES,
    NON_SECURITY_TYPES,
    signal_confidence_semantics,
)
from .ai_candidates import candidate_row
from .h2_list import h2_list
from .theme_heat import theme_heat as stored_theme_heat
from .latest_rows import ranked_ids
from .mainstream import mainstream_list
from .level_semantics import build_level_semantics, canonical_evidence
from .models import (
    ChipSnapshot,
    CorporateAction,
    DataQuality,
    EmergingIssuer,
    Event,
    FundamentalSnapshot,
    GroupDailyScore,
    GroupMembership,
    IngestionRun,
    Instrument,
    MarketBar,
    MonthlyRevenue,
    NewsItem,
    PortfolioPosition,
    RawPayload,
    Signal,
    SignalEvaluation,
    SignalSettlement,
    StrategyVersion,
    TechnicalFeature,
    ThemeGroup,
    TrackingPlan,
    UserSetting,
)
from worker.pipeline import _group_board, summarize_backtest
from worker.monthly_revenue import SUPERSEDED_KEY
from worker.news_llm import PROMPT_VERSION as NEWS_PROMPT_VERSION
from worker.news_llm import done_results as news_done_results
from worker.backfill import (
    BACKFILL_SCOPES,
    backfill_run_dict,
    coverage_report,
    get_backfill_run,
    resolve_backfill_scope,
)
from .decision import (
    ACTION_LABELS,
    ACTION_TIER_VERSION,
    ACTION_TIERS,
    ACTION_VIEWS,
    DEFAULT_ACTION_VIEW,
    HOLDING_STATE_ORDER,
    ActionTierRow,
    action_tier_sort_key,
    action_view_hidden_reason,
    build_action_summaries,
    build_decision_summaries,
    build_decision_summary,
    compose_action_tier_rows,
    latest_official_as_of,
    position_holding_ids,
)
from .glossary import GLOSSARY_VERSION, glossary_terms
from .group_flow import stored_workbench_flow as group_flow_view
from .list_status import hot_stocks as hot_stocks_view
from .list_status import mine as mine_view
from .market_overview import market_bars_count, market_overview
from .theme_member_view import (
    latest_bars,
    member_columns,
    member_context,
    sort_members,
)
from .theme_table import THEME_CANDIDATE_GROUP_TYPE, parse_membership_source
from .news import (
    _is_verified_theme_for_instrument,
    _verified_theme_ids_from_rows,
    active_memberships,
    ensure_news_projection,
    is_verified_theme,
)
from .news_list import (
    codes_containing,
    current_version,
    listed_with_codes,
    news_with_codes,
    stored_page,
    stored_scope,
)
from .news_theme_filter import (
    NEWS_TIME_BASIS_RANK,
    NEWS_TIME_PRECISION_RANK,
    listed_page,
    news_list_page,
    related_news_condition,
    symbol_news_condition,
    text_news_condition,
    theme_news_condition,
    watched_news_condition,
)
from .news_candidate_check import (
    CANDIDATE_CHECK_VERSION,
    check_candidate,
    listed_name_keys,
    source_text,
)
from .product_time import (
    build_news_product_time,
    build_signal_product_time,
)
from .portfolio_values import read_portfolio_value
from .portfolio_quotes import portfolio_quote
from .trading_halts import halt_dict, halt_on
from .units import (
    MAX_SAFE_SHARES,
    share_quantity_dict,
    shares_from_position_quantity,
    trusted_position_shares,
    volume_exact_text,
)
from .strategies import REGISTRY
from .signal_versions import product_signal, product_signal_ids
from .response_cache import EXPOSED_HEADERS, CacheContext, build_route_class
from .strategy_board import strategy_board
from .strategy_lists import UnknownStrategy, read_list
from .stock_bars import (
    DEFAULT_LIMIT as BARS_DEFAULT_LIMIT,
    MAX_LIMIT as BARS_MAX_LIMIT,
    build_stock_bars,
)
from .tracking_plan_view import (
    PlanScope,
    plan_dict,
    plan_list_query,
    plan_sessions,
    plan_summary,
    tracking_meta,
)
from .tracking_plans import (
    PlanRequestError,
    cancel_plan,
    create_plan,
    create_plan_from_pick,
    open_plan_ids,
)


LOGGER = logging.getLogger(__name__)
# Shared answers are cached and personal ones marked no-store per route (#1666, app.response_cache,
# docs/spec/api_cache.md); the session and the data date are looked up when a request comes, so tests'
# get_db overrides apply.
CACHE_CONTEXT = CacheContext(
    session_provider=lambda request: request.app.dependency_overrides.get(
        get_db, get_db
    ),
    read_data_date=lambda db: _dashboard_run(db)[3],
)
router = APIRouter(prefix=API_PREFIX, route_class=build_route_class(CACHE_CONTEXT))

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 100
# ``include=<section>`` (repeatable): optional sections a GET builds only on
# request (#601).  A plain Python default keeps direct calls working.
IncludeQuery = Annotated[list[str] | None, Query()]
# Free-text ``q`` of /stocks, /instruments and /signals (#602): matched as
# literal text, so ``%`` and ``_`` are not wildcards; longer is a 422.
SEARCH_MAX_LENGTH = 100
SearchQuery = Annotated[str | None, Query(max_length=SEARCH_MAX_LENGTH)]


def _search_term(q: str | None) -> str | None:
    return q.strip() if q and q.strip() else None


def _contains_text(term: str, *columns: Any) -> Any:
    """Case-insensitive substring match with LIKE wildcards escaped."""

    return or_(*(column.icontains(term, autoescape=True) for column in columns))


def _effective_page_size(page_size: int, limit: int | None) -> int:
    """Keep the old limit query parameter usable while standardising paging."""

    return limit if limit is not None else page_size


def _paginate_query(
    db: Session,
    query: Any,
    *,
    page: int,
    page_size: int,
    order_by: tuple[Any, ...],
) -> tuple[list[Any], int]:
    total = (
        db.scalar(select(func.count()).select_from(query.order_by(None).subquery()))
        or 0
    )
    rows = db.scalars(
        query.order_by(*order_by).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return rows, int(total)


def _page_response(
    items: list[dict[str, Any]], *, page: int, page_size: int, total: int
) -> dict[str, Any]:
    total_pages = (total + page_size - 1) // page_size if total else 0
    return {
        "items": items,
        "pagination": {
            "page": page,
            "page_size": page_size,
            "total": total,
            "total_pages": total_pages,
            "has_previous": page > 1,
            "has_next": page < total_pages,
        },
    }


def get_db():
    db = SessionLocal()
    # The API's reads share the verified TAIEX sessions per write stamp (#1724).
    db.info[SESSION_CACHE_OPT_IN] = True
    try:
        yield db
    finally:
        db.close()


def as_date(value: date | None) -> str | None:
    return value.isoformat() if value else None


def as_datetime(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _utc_aware(value: datetime | None) -> datetime | None:
    """Expose a stored instant as aware UTC (docs/NEWS_SPEC.md §6).

    DateTime columns written by the workers hold naive UTC; the API states the
    zone so ``product_time`` and the frontend need not guess one.
    """

    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def as_utc_datetime(value: datetime | None) -> str | None:
    return as_datetime(_utc_aware(value))


def instrument_dict(item: Instrument | None) -> dict[str, Any] | None:
    if not item:
        return None
    return {
        "id": item.id,
        "market": item.market,
        "exchange": item.exchange,
        "symbol": item.symbol,
        "name": item.name,
        "industry": item.industry,
        "instrument_type": item.instrument_type,
        "etf_category": item.etf_category,
        "listing_date": as_date(item.listing_date),
        "is_watchlisted": item.is_watchlisted,
        "status": item.status,
    }


def bar_dict(item: MarketBar | None) -> dict[str, Any] | None:
    if not item:
        return None
    return {
        "date": as_date(item.trading_date),
        "open": item.open,
        "high": item.high,
        "low": item.low,
        "close": item.close,
        "adj_close": item.adj_close,
        "volume": item.volume,
        "volume_exact": volume_exact_text(item.volume),
        "turnover": item.turnover,
        "turnover_status": item.turnover_status,
        "turnover_reason": item.turnover_reason,
        "source": item.source,
        "data_as_of": as_datetime(item.data_as_of),
        "collected_at": as_utc_datetime(item.collected_at),
        "is_suspended": bool(item.is_suspended),
    }


def chip_group_dict(group: GroupProvenance | None) -> dict[str, Any] | None:
    if group is None:
        return None
    return {
        "source": group.source,
        "data_as_of": as_datetime(group.data_as_of),
        "collected_at": as_utc_datetime(group.collected_at),
    }


def chip_dict(item: ChipSnapshot) -> dict[str, Any]:
    groups = stored_groups(item)
    return {
        "date": as_date(item.trading_date),
        "foreign_buy": item.foreign_buy,
        "trust_buy": item.trust_buy,
        "dealer_buy": item.dealer_buy,
        "margin_balance": item.margin_balance,
        "margin_change": item.margin_change,
        "short_balance": item.short_balance,
        "borrowed_sell": item.borrowed_sell,
        "day_trade_ratio": item.day_trade_ratio,
        "source": item.source,
        "data_as_of": as_datetime(item.data_as_of),
        "collected_at": as_utc_datetime(item.collected_at),
        # Per-group provenance (Issue #395); null when the row has no such file.
        "institutional": chip_group_dict(groups["institutional"]),
        "margin": chip_group_dict(groups["margin"]),
    }


def quality_dict(item: DataQuality) -> dict[str, Any]:
    return {
        "entity_type": item.entity_type,
        "entity_key": item.entity_key,
        "as_of_date": as_date(item.as_of_date),
        "status": item.status,
        "missing_fields": item.missing_fields_json or [],
        "checks": item.checks_json or {},
        "source": item.source,
        "checked_at": as_utc_datetime(item.checked_at),
    }


def raw_payload_dict(item: RawPayload) -> dict[str, Any]:
    return {
        "id": item.id,
        "ingestion_run_id": item.ingestion_run_id,
        "source": item.source,
        "endpoint": item.endpoint,
        "sha256": item.sha256,
        "data_as_of": item.data_as_of,
        "collected_at": as_utc_datetime(item.collected_at),
    }


def event_dict(db: Session, item: Event) -> dict[str, Any]:
    instrument = db.get(Instrument, item.instrument_id) if item.instrument_id else None
    return {
        "id": item.id,
        "date": as_date(item.event_date),
        "type": item.event_type,
        "title": item.title,
        "description": item.description,
        "instrument": instrument_dict(instrument),
        "source": item.source,
        "endpoint": item.endpoint,
        "raw_payload_id": item.raw_payload_id,
        "data_as_of": item.data_as_of,
        "collected_at": as_utc_datetime(item.collected_at),
    }


def settlement_dict(item: SignalSettlement) -> dict[str, Any]:
    return {
        "id": item.id,
        "horizon": item.horizon,
        "settlement_date": as_date(item.settlement_date),
        "final_status": item.final_status,
        "first_trigger": item.first_trigger,
        "return_or_risk": item.return_or_risk,
        "incomparable_reason": item.incomparable_reason,
        "source": item.source,
        "data_time": item.data_time,
        "execution_date": as_date(item.execution_date),
        "execution_price": item.execution_price,
        "comparable": item.comparable,
        "data_quality": item.data_quality,
        "tracking_rules": item.tracking_rules,
    }


def evaluation_dict(item: SignalEvaluation) -> dict[str, Any]:
    return {
        "id": item.id,
        "session_date": as_date(item.session_date),
        "session_no": item.session_no,
        "ohlc": item.ohlc_json,
        "adjusted_ohlc": item.adjusted_ohlc_json,
        "volume": item.volume,
        "volume_ratio_20d": item.volume_ratio_20d,
        "pullback_price_trigger": item.pullback_price_trigger,
        "breakout_price_trigger": item.breakout_price_trigger,
        "target_price_trigger": item.target_price_trigger,
        "invalid_price_trigger": item.invalid_price_trigger,
        "institutional_confirmation": item.institutional_confirmation,
        "leverage_confirmation": item.leverage_confirmation,
        "subgroup_confirmation": item.subgroup_confirmation,
        "full_confirmation": item.full_confirmation,
        "status": item.status,
        "reason": item.reason,
        "source": item.source,
        "data_time": item.data_time,
        "execution_date": as_date(item.execution_date),
        "execution_price": item.execution_price,
        "corporate_action_applied": item.corporate_action_applied,
        "suspended": item.suspended,
        "comparable": item.comparable,
        "trigger_order": item.trigger_order,
        "data_quality": item.data_quality,
    }


def latest_official_attempt(db: Session) -> IngestionRun | None:
    """The newest official collect run of any status, with or without data."""

    return db.scalar(
        select(IngestionRun)
        .where(
            IngestionRun.run_type == "collect",
            IngestionRun.source == "official",
        )
        .order_by(
            desc(IngestionRun.updated_at),
            desc(IngestionRun.started_at),
            desc(IngestionRun.id),
        )
        .limit(1)
    )


def _latest_score_rows(db: Session, *where: Any) -> dict[str, GroupDailyScore]:
    """Each group's newest score (trading_date desc, id desc) among WHERE.

    Only those rows are loaded: reading every day's row and keeping the first
    per group decoded about 1,400 ``details_json`` documents per call, 0.6 s on
    the production copy (#462). The dict is in the same order as before.
    """

    order_by = (desc(GroupDailyScore.trading_date), desc(GroupDailyScore.id))
    rows = db.scalars(
        select(GroupDailyScore)
        .where(
            GroupDailyScore.id.in_(
                ranked_ids(
                    GroupDailyScore.id,
                    partition_by=GroupDailyScore.group_id,
                    order_by=order_by,
                    where=where,
                )
            )
        )
        .order_by(*order_by)
    ).all()
    return {row.group_id: row for row in rows}


def latest_scores(db: Session) -> dict[str, GroupDailyScore]:
    return _latest_score_rows(db)


def scores_as_of(db: Session, as_of: date | None) -> dict[str, GroupDailyScore]:
    if as_of is None:
        # Product ranking is official-snapshot scoped.  Do not let an
        # unscoped legacy score look like a current market ranking.
        return {}
    return _latest_score_rows(db, GroupDailyScore.trading_date <= as_of)


def _score_details(score: GroupDailyScore | None) -> dict[str, Any]:
    return score.details_json if score and isinstance(score.details_json, dict) else {}


def _candidate_symbols(score: GroupDailyScore | None) -> list[str]:
    symbols = _score_details(score).get("candidate_symbols")
    # Retain ordered display text, including repeated symbols across markets.
    # Malformed JSON is not coerced into a new symbol or a renderable object.
    return (
        [symbol for symbol in symbols if type(symbol) is str and symbol.strip()]
        if isinstance(symbols, list)
        else []
    )


def _public_candidate_identity(
    db: Session | None, group: ThemeGroup, score: GroupDailyScore | None
) -> dict[str, Any]:
    """Verify the whole source-day envelope; never infer identities from symbols.

    This is a historical display projection, not current action eligibility.
    Status/type/category are current metadata; only membership dates have
    historical bounds. IDs are strings on the public JSON/JavaScript boundary.
    """
    empty = {
        "public_candidate_identity_version": "instrument-id-string-v1",
        "candidate_instruments": [],
    }
    details = _score_details(score)
    symbols, candidates = (
        details.get("candidate_symbols"),
        details.get("candidate_instruments"),
    )
    if (
        db is None
        or not score
        or score.group_id != group.id
        or not score.trading_date
        or details.get("candidate_identity_version") != "instrument-id-v1"
        or not isinstance(symbols, list)
        or not isinstance(candidates, list)
        or len(candidates) > MAX_GROUP_CANDIDATES
        or len(symbols) != len(candidates)
        or any(type(symbol) is not str or not symbol.strip() for symbol in symbols)
    ):
        return empty
    ids, pairs = set(), set()
    for candidate in candidates:
        if not isinstance(candidate, dict):
            return empty
        item_id, exchange, symbol = (
            candidate.get(key) for key in ("instrument_id", "exchange", "symbol")
        )
        if (
            type(item_id) is not int
            or not 0 < item_id <= 9223372036854775807
            or type(exchange) is not str
            or not exchange.strip()
            or type(symbol) is not str
            or not symbol.strip()
            or item_id in ids
            or (exchange, symbol) in pairs
        ):
            return empty
        ids.add(item_id)
        pairs.add((exchange, symbol))
    if [candidate["symbol"] for candidate in candidates] != symbols or not candidates:
        return empty
    rows = db.execute(
        select(
            Instrument.id,
            Instrument.exchange,
            Instrument.symbol,
            Instrument.instrument_type,
            Instrument.etf_category,
        )
        .join(GroupMembership, GroupMembership.instrument_id == Instrument.id)
        .where(
            Instrument.id.in_(ids),
            GroupMembership.group_id == group.id,
            GroupMembership.valid_from <= score.trading_date,
            (
                GroupMembership.valid_to.is_(None)
                | (GroupMembership.valid_to >= score.trading_date)
            ),
        )
    ).all()
    etf_group = (
        group.group_type in {"etf", "instrument_theme"} or "etf" in group.name.lower()
    )
    source_members = {
        item_id: (exchange, symbol)
        for item_id, exchange, symbol, kind, category in rows
        if (
            (kind == "etf" and category in ETF_CATEGORIES)
            if etf_group
            else kind in {"stock", "ipo"}
        )
    }
    if any(
        source_members.get(candidate["instrument_id"])
        != (candidate["exchange"], candidate["symbol"])
        for candidate in candidates
    ):
        return empty
    return {
        **empty,
        "candidate_instruments": [
            {
                "instrument_id": str(candidate["instrument_id"]),
                "exchange": candidate["exchange"],
                "symbol": candidate["symbol"],
            }
            for candidate in candidates
        ],
    }


def score_dict(
    group: ThemeGroup, score: GroupDailyScore | None, db: Session | None = None
) -> dict[str, Any]:
    if not score:
        return {
            "group_id": group.id,
            "name": group.name,
            "group_type": group.group_type,
            "score": None,
            "rank": None,
            "trading_date": None,
            "data_quality": "missing",
            "eligible_members": 0,
            "metrics": {},
            "candidates": [],
            **_public_candidate_identity(db, group, None),
            "benchmark": None,
            "leaderboard": None,
        }
    details = _score_details(score)
    return {
        "group_id": group.id,
        "name": group.name,
        "group_type": group.group_type,
        "score": score.score,
        "rank": score.rank,
        "trading_date": as_date(score.trading_date),
        "data_quality": score.data_quality,
        "eligible_members": score.eligible_members,
        "metrics": {
            "relative_return": score.relative_return,
            "relative_return_1d": score.relative_return_1d,
            "relative_return_5d": score.relative_return_5d,
            "relative_return_20d": score.relative_return_20d,
            "breadth": score.breadth,
            "volume_strength": score.volume_strength,
            "institutional_flow": score.institutional_flow,
            "catalyst": score.catalyst,
        },
        "candidates": _candidate_symbols(score),
        **_public_candidate_identity(db, group, score),
        "benchmark": details.get("benchmark"),
        "benchmark_returns": details.get("benchmark_returns", {}),
        "leaderboard": details.get("leaderboard"),
        "methodology": details.get("methodology", {}),
    }


def _group_display_name(group: ThemeGroup) -> str:
    if is_verified_theme(group):
        return group.display_name_zh.strip()
    return "族群待確認"


def _group_display_description(group: ThemeGroup, score: GroupDailyScore | None) -> str:
    if group.display_description_zh:
        return group.display_description_zh
    if group.group_type == "etf":
        return "依官方 ETF 分類獨立排行，不與公司股票族群混排。"
    if group.group_type == "daily_hot_group":
        return "依官方資料與有效成員日期建立的新上市觀察族群。"
    if score and score.eligible_members is not None:
        return "依官方共同產業分類與有效成員日期計算的市場族群。"
    return "官方分類名稱尚待對照；資料不足時不列入熱門排行。"


def _theme_qualified(group: ThemeGroup, score: GroupDailyScore | None) -> bool:
    if not score or not is_verified_theme(group):
        return False
    details = _score_details(score)
    return bool(
        score.data_quality == "complete"
        and (score.eligible_members or 0) >= 3
        and score.rank is not None
        and details.get("benchmark") == "TAIEX"
    )


def _product_group_taxonomy_statuses(
    db: Session, as_of: date | None
) -> dict[str, bool]:
    """Batch-compute official group validity for one product cutoff."""

    key = as_of.isoformat() if as_of else "none"
    cache = db.info.setdefault("_product_group_taxonomy", {})
    if key in cache:
        return cache[key]
    effective_date = as_of or date.today()
    official_groups = db.scalars(
        select(ThemeGroup).where(
            ThemeGroup.active.is_(True),
            ThemeGroup.source.like("%official OpenAPI%"),
        )
    ).all()
    groups = {group.id: group for group in official_groups}
    statuses = {group.id: bool(is_verified_theme(group)) for group in official_groups}
    if official_groups:
        group_ids = list(statuses)
        # Only the columns the checks read: every current membership's whole
        # row and instrument took half of the home page's CPU time (#1794).
        rows = db.execute(
            select(
                GroupMembership.group_id,
                GroupMembership.source,
                Instrument.exchange,
                Instrument.industry,
                Instrument.etf_category,
                Instrument.instrument_type,
            )
            .join(Instrument, Instrument.id == GroupMembership.instrument_id)
            .where(
                GroupMembership.group_id.in_(group_ids),
                GroupMembership.valid_from <= effective_date,
                (
                    GroupMembership.valid_to.is_(None)
                    | (GroupMembership.valid_to >= effective_date)
                ),
                Instrument.status == "active",
            )
        ).all()
        seen_members: dict[str, int] = {group_id: 0 for group_id in group_ids}
        for row in rows:
            if "official OpenAPI" not in str(row.source or ""):
                continue
            seen_members[row.group_id] += 1
            # The row carries both the membership's and the instrument's columns.
            statuses[row.group_id] = statuses[
                row.group_id
            ] and _is_verified_theme_for_instrument(groups[row.group_id], row, row)
        for group_id, count in seen_members.items():
            statuses[group_id] = statuses[group_id] and count > 0
    cache[key] = statuses
    return statuses


def _product_group_taxonomy_verified(
    db: Session,
    group: ThemeGroup,
    as_of: date | None,
) -> bool:
    """Keep stale cross-exchange group memberships out of product pages.

    Official collectors write the exchange on every membership.  A legacy
    group can still look official by name while containing a TPEx numeric code
    interpreted with the TWSE namespace (or vice versa).  Product ranking is
    therefore fail-closed until every current official membership agrees with
    the exchange-aware canonical group.  Small fixture/legacy groups that do
    not claim the official OpenAPI provenance retain the existing product
    behaviour for backwards-compatible tests and audit views.
    """

    if "official OpenAPI" not in str(group.source or ""):
        # Non-official rows remain visible to the existing audit/fixture
        # surface; ``theme_product_dict`` still marks them unqualified.
        return True
    return _product_group_taxonomy_statuses(db, as_of).get(group.id, False)


def _stock_group_row(
    db: Session,
    membership: GroupMembership,
    instrument: Instrument,
    as_of: date | None,
) -> dict[str, Any]:
    """One stock-detail membership row; unverified rows carry no group name.

    Uses the theme pages' taxonomy gate at the same cutoff, and for official
    groups also checks this row against the instrument's own code, so a
    pre-D0 mismatched row stays fail-closed (docs/INDUSTRY_CLASSIFICATION.md §5.1).
    """

    group = db.get(ThemeGroup, membership.group_id)
    verified = bool(
        group is not None
        and is_verified_theme(group)
        and _product_group_taxonomy_verified(db, group, as_of)
        and (
            "official OpenAPI" not in str(group.source or "")
            or _is_verified_theme_for_instrument(group, membership, instrument)
        )
    )
    return {
        "id": membership.group_id,
        "name": group.name if verified else None,
        "display_name": group.display_name_zh.strip() if verified else None,
        "verified": verified,
        "valid_from": as_date(membership.valid_from),
        "valid_to": as_date(membership.valid_to),
    }


def _theme_missing_reasons(
    group: ThemeGroup, score: GroupDailyScore | None
) -> list[str]:
    if not group.active:
        return ["此族群已停用"]
    if not score:
        return ["尚無族群分數"]
    missing: list[str] = []
    if score.data_quality != "complete":
        missing.append("族群資料尚未完整")
    if (score.eligible_members or 0) < 3:
        missing.append(f"有效成員僅 {score.eligible_members or 0} 檔，至少需要 3 檔")
    if score.rank is None:
        missing.append("尚未完成排行")
    if _score_details(score).get("benchmark") != "TAIEX":
        missing.append("缺少 TAIEX 基準")
    return missing


def _theme_why_hot(score: GroupDailyScore | None) -> list[str]:
    if not score:
        return []
    values = (
        ("relative_return_20d", "20 日相對 TAIEX"),
        ("breadth", "成員廣度"),
        ("volume_strength", "量能強度"),
        ("institutional_flow", "法人籌碼"),
    )
    reasons: list[str] = []
    for field, label in values:
        value = getattr(score, field, None)
        if value is not None:
            if field == "breadth":
                reasons.append(f"{label} {value:.0%}")
            else:
                reasons.append(f"{label} {value:.2%}")
    return reasons[:3]


def _safe_group_description(group: ThemeGroup, score: GroupDailyScore | None) -> str:
    if not is_verified_theme(group):
        return "官方族群名稱尚待核實，暫不納入產品解讀。"
    if group.display_description_zh:
        return group.display_description_zh
    if group.group_type == "etf":
        return "依官方 ETF 分類獨立排行，不與公司族群混合。"
    if group.group_type == "daily_hot_group":
        return "依上市日期建立的短期觀察族群。"
    if score and score.eligible_members is not None:
        return "依官方共同產業分類建立的市場族群。"
    return "官方族群資料尚未完整。"


def _safe_theme_missing_reasons(
    group: ThemeGroup, score: GroupDailyScore | None
) -> list[str]:
    if not group.active:
        return ["此族群目前未啟用"]
    if not is_verified_theme(group):
        return ["官方族群名稱尚待核實"]
    if not score:
        return ["尚無已驗證的族群資料"]
    missing: list[str] = []
    if score.data_quality != "complete":
        missing.append("族群資料尚未完整")
    if (score.eligible_members or 0) < 3:
        missing.append(
            f"目前只有 {score.eligible_members or 0} 檔有效成員，至少需要 3 檔"
        )
    if score.rank is None:
        missing.append("尚未取得有效排行")
    if _score_details(score).get("benchmark") != "TAIEX":
        missing.append("缺少 TAIEX 基準")
    return missing


def _safe_theme_why_hot(score: GroupDailyScore | None) -> list[str]:
    if not score:
        return []
    values = (
        ("relative_return_20d", "20 日相對 TAIEX"),
        ("breadth", "成員上漲廣度"),
        ("volume_strength", "成交量強度"),
        ("institutional_flow", "法人籌碼確認"),
    )
    reasons: list[str] = []
    for field, label in values:
        value = getattr(score, field, None)
        if value is not None:
            reasons.append(
                f"{label} {value:.0%}" if field == "breadth" else f"{label} {value:.2%}"
            )
    return reasons[:3]


def theme_product_dict(
    group: ThemeGroup, score: GroupDailyScore | None, db: Session | None = None
) -> dict[str, Any]:
    details = _score_details(score)
    qualified = _theme_qualified(group, score)
    metrics = {
        "relative_return_1d": score.relative_return_1d if score else None,
        "relative_return_5d": score.relative_return_5d if score else None,
        "relative_return_20d": score.relative_return_20d if score else None,
        "breadth": score.breadth if score else None,
        "volume_strength": score.volume_strength if score else None,
        "institutional_flow": score.institutional_flow if score else None,
    }
    return {
        "theme_id": group.id,
        "display_name": _group_display_name(group),
        "description": _safe_group_description(group, score),
        "category": group.display_category
        or ("ETF" if group.group_type == "etf" else "股票族群"),
        "name_status": group.name_status,
        "qualified": qualified,
        "score": score.score if score else None,
        "rank": score.rank if score and qualified else None,
        "trading_date": as_date(score.trading_date) if score else None,
        "data_quality": score.data_quality if score else "missing",
        "eligible_members": score.eligible_members if score else 0,
        "minimum_members": 3,
        "metrics": metrics,
        "why_hot": _safe_theme_why_hot(score) if qualified else [],
        "missing_reasons": []
        if qualified
        else _safe_theme_missing_reasons(group, score),
        "candidate_symbols": _candidate_symbols(score) if qualified else [],
        **_public_candidate_identity(db, group, score if qualified else None),
        "benchmark": details.get("benchmark") if score else None,
        "benchmark_returns": details.get("benchmark_returns", {}) if score else {},
        "leaderboard": details.get("leaderboard") if score else None,
        "methodology": details.get("methodology", {}) if score else {},
    }


def _encode_cursor(offset: int) -> str:
    raw = json.dumps({"offset": max(0, int(offset))}, separators=(",", ":")).encode(
        "utf-8"
    )
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _encode_action_cursor(offset: int, holdings: list[int] | None) -> str:
    """An action-list cursor; ``holdings`` is the tier-0 order an earlier page built."""

    payload: dict[str, Any] = {"offset": max(0, int(offset))}
    if holdings is not None:
        payload["holdings"] = holdings
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _action_cursor_holdings(cursor: str | None) -> list[int] | None:
    """The holding order carried by an action-list cursor (#278), if any."""

    if not cursor:
        return None
    _decode_cursor(cursor)
    padded = cursor + "=" * (-len(cursor) % 4)
    value = json.loads(base64.urlsafe_b64decode(padded.encode("ascii"))).get("holdings")
    if isinstance(value, list) and all(type(item) is int for item in value):
        return value
    return None


def _decode_cursor(cursor: str | None) -> int:
    if not cursor:
        return 0
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
        offset = int(payload["offset"])
        if offset < 0:
            raise ValueError
        return offset
    except (ValueError, KeyError, TypeError, json.JSONDecodeError, binascii.Error):
        raise HTTPException(status_code=400, detail="invalid cursor")


def _cursor_response(
    items: list[dict[str, Any]],
    *,
    offset: int,
    limit: int,
    total: int,
    data_as_of: str | None,
    sort: str,
) -> dict[str, Any]:
    has_more = offset + len(items) < total
    return {
        "items": items,
        "meta": {
            "limit": limit,
            "next_cursor": _encode_cursor(offset + len(items)) if has_more else None,
            "has_more": has_more,
            "sort": sort,
            "data_as_of": data_as_of,
            "total": total,
        },
    }


def _directory_response(
    items: list[dict[str, Any]],
    *,
    page: int,
    page_size: int,
    total: int,
    q: str | None,
    data_as_of: str | None,
    sort: str,
) -> dict[str, Any]:
    total_pages = (total + page_size - 1) // page_size if total else 0
    return {
        "items": items,
        "meta": {
            "page": page,
            "page_size": page_size,
            "total": total,
            "total_pages": total_pages,
            "has_previous": page > 1,
            "has_next": page < total_pages,
            "q": q or "",
            "sort": sort,
            "data_as_of": data_as_of,
        },
    }


def _summary_preview(value: str | None, max_length: int = 120) -> str | None:
    if not value:
        return None
    cleaned = " ".join(str(value).split())
    if len(cleaned) <= max_length:
        return cleaned
    return cleaned[: max_length - 1].rstrip() + "…"


def _news_order_by() -> tuple[Any, ...]:
    """Newest first by the persisted display time, which an index covers.

    ``/api/news`` orders by the full key (``news_theme_filter.news_list_page``).
    """

    return (
        desc(NewsItem.display_time).nullslast(),
        desc(NewsItem.canonical_key),
        desc(NewsItem.id),
    )


_NEWS_TIME_BASIS_RANK = NEWS_TIME_BASIS_RANK
_NEWS_TIME_PRECISION_RANK = NEWS_TIME_PRECISION_RANK


def _news_time_view(db: Session, item: Any) -> tuple[datetime | None, str, str]:
    """Return the persisted immutable display-time fields of an item or a list row.

    Rows written before the temporal migration may not have the derived
    columns.  Those rows use the same conservative fallback until the
    idempotent Event projection reconciles them.
    """

    persisted_time = getattr(item, "display_time", None)
    persisted_basis = getattr(item, "time_basis", None)
    persisted_precision = getattr(item, "time_precision", None)
    if (
        persisted_time is not None
        and persisted_basis in _NEWS_TIME_BASIS_RANK
        and persisted_precision in _NEWS_TIME_PRECISION_RANK
    ):
        if persisted_time.tzinfo is not None:
            persisted_time = persisted_time.replace(tzinfo=None)
        return persisted_time, persisted_basis, persisted_precision

    published_at = getattr(item, "published_at", None)
    if published_at is not None:
        return published_at, "published", "datetime"
    event_at = getattr(item, "event_at", None)
    if event_at is not None:
        return event_at, "event", "datetime"
    event_date = getattr(item, "event_date", None)
    if event_date is None and item.event_id:
        event = db.get(Event, item.event_id)
        event_date = event.event_date if event else None
    if event_date is not None:
        return datetime.combine(event_date, datetime.min.time()), "event_date", "date"
    collected_at = getattr(item, "collected_at", None)
    if collected_at is not None:
        return collected_at, "collected", "datetime"
    return None, "unverified", "none"


def _encode_news_cursor(db: Session, item: NewsItem) -> str:
    display_time, time_basis, time_precision = _news_time_view(db, item)
    payload = {
        "display_time": display_time.isoformat() if display_time else None,
        "time_basis": time_basis,
        "time_precision": time_precision,
        "canonical_key": item.canonical_key,
        "id": item.id,
    }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_news_cursor(cursor: str | None) -> tuple[Any, ...] | None:
    if not cursor:
        return None
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
        if not isinstance(payload, dict):
            raise ValueError
        display_time = payload.get("display_time")
        parsed_time = (
            datetime.fromisoformat(display_time) if display_time else datetime.min
        )
        if parsed_time.tzinfo is not None:
            parsed_time = parsed_time.replace(tzinfo=None)
        time_basis = str(payload["time_basis"])
        time_precision = str(payload["time_precision"])
        canonical_key = payload["canonical_key"]
        if not isinstance(canonical_key, str):
            raise ValueError
        canonical_key.encode("utf-8")
        item_id = int(payload["id"])
        if (
            time_basis not in _NEWS_TIME_BASIS_RANK
            or time_precision not in _NEWS_TIME_PRECISION_RANK
            or not 1 <= item_id < 2**63
        ):
            raise ValueError
        return (
            parsed_time,
            _NEWS_TIME_BASIS_RANK[time_basis],
            _NEWS_TIME_PRECISION_RANK[time_precision],
            canonical_key,
            item_id,
        )
    except (
        ValueError,
        KeyError,
        TypeError,
        json.JSONDecodeError,
        binascii.Error,
        UnicodeDecodeError,
    ):
        raise HTTPException(status_code=400, detail="invalid cursor")


def _watchlist_symbol_keys(db: Session) -> set[str]:
    """Watchlisted instruments as the two forms ``news_items.symbols_json`` uses.

    Media rows store ``EXCHANGE:SYMBOL``; official projections store the bare
    code. Listed and OTC codes never repeat, so the bare code is one stock.
    """

    keys: set[str] = set()
    for exchange, symbol in db.execute(
        select(Instrument.exchange, Instrument.symbol).where(
            Instrument.is_watchlisted.is_(True)
        )
    ):
        keys.update((f"{exchange}:{symbol}", symbol))
    return keys


@dataclass(frozen=True)
class NewsRelations:
    """The rows ``news_dict`` shows with a page of items, each table read once (#1956)."""

    events: dict[int, Event]
    instruments: dict[int, Instrument]
    listed: dict[tuple[str, str], Instrument]
    memberships: dict[int, list[tuple[GroupMembership, ThemeGroup]]]
    themes: dict[str, ThemeGroup]
    raw_payloads: dict[int, RawPayload]


def news_relations(db: Session, items: Iterable[NewsItem]) -> NewsRelations:
    """Six statements, whatever the number of items (empty lists are asked too)."""

    items = list(items)

    def by_id(model: Any, ids: set[Any]) -> dict[Any, Any]:
        return {
            row.id: row for row in db.scalars(select(model).where(model.id.in_(ids)))
        }

    events = by_id(Event, {item.event_id for item in items if item.event_id})
    instrument_ids = {row.instrument_id for row in events.values() if row.instrument_id}
    memberships = active_memberships(db, instrument_ids)
    # An item whose event is gone is shown as a feed item.
    feed = [item for item in items if item.event_id not in events]
    codes = {
        str(value).partition(":")[2]
        for item in feed
        for value in item.symbols_json or []
    } - {""}
    return NewsRelations(
        events=events,
        instruments=by_id(Instrument, instrument_ids),
        listed={
            (row.exchange, row.symbol): row
            for row in db.scalars(
                select(Instrument).where(Instrument.symbol.in_(codes))
            )
        },
        memberships=memberships,
        themes=by_id(
            ThemeGroup,
            {theme_id for item in feed for theme_id in item.theme_ids_json or []},
        )
        | {group.id: group for rows in memberships.values() for _, group in rows},
        raw_payloads=by_id(
            RawPayload, {item.raw_payload_id for item in feed if item.raw_payload_id}
        ),
    )


def _news_theme_ids(
    db: Session, item: NewsItem, relations: NewsRelations | None = None
) -> list[str]:
    """Recompute safe themes from current membership, never legacy JSON alone."""

    if getattr(item, "time_consistency", None) == "conflict":
        return []
    relations = relations or news_relations(db, [item])
    event = relations.events.get(item.event_id)
    if event is not None:
        return _verified_theme_ids_from_rows(
            event,
            relations.instruments.get(event.instrument_id),
            relations.memberships.get(event.instrument_id, []),
        )
    return [
        theme_id
        for theme_id in (item.theme_ids_json or [])
        if is_verified_theme(relations.themes.get(theme_id))
    ]


# Master statuses whose stock still trades: its page has current quotes.  A
# delisted or transferred row without an active one is shown as 已下市 (#512).
_TRADING_STATUSES = frozenset({"active", "dormant"})


def _master_listing(status: str) -> str:
    return "listed" if status in _TRADING_STATUSES else "delisted"


def _candidate_instrument(
    rows: list[tuple[str, str, str]], written: str
) -> tuple[str, str, str] | None:
    """The (exchange, name, listing) an AI symbol candidate is shown with.

    ``rows`` are the master's (exchange, name, status) for the candidate's code and
    ``written`` is the exchange the model wrote.  The model often gets the exchange
    wrong (#264), so a code whose master has exactly one active row is shown with
    that row's exchange.  Otherwise the written exchange's row is used, or the
    code's only row when the written exchange has none.  ``listing`` is
    ``listed`` for a trading status and ``delisted`` for the rest (#512).
    ``None``: the master cannot name the code (no row, or several rows and none
    on the written exchange).
    """

    row = candidate_row(rows, written, 2)
    if row is None:
        return None
    return row[0], row[1], "listed" if row[2] == "active" else _master_listing(row[2])


def _latest_emerging_names(db: Session, codes: set[str]) -> dict[str, str]:
    """Names of ``codes`` on the newest stored TPEx emerging roster (#512).

    Only the newest roster counts, so a company that has since listed, or left
    the emerging market, is not named 興櫃 from an older roster.
    """

    if not codes:
        return {}
    latest = db.scalar(select(func.max(EmergingIssuer.as_of_date)))
    if latest is None:
        return {}
    return dict(
        db.execute(
            select(EmergingIssuer.symbol, EmergingIssuer.name).where(
                EmergingIssuer.as_of_date == latest,
                EmergingIssuer.symbol.in_(codes),
            )
        ).all()
    )


def news_ai_map(db: Session, items: Iterable[NewsItem]) -> dict[int, dict[str, Any]]:
    """Done LLM result of the current prompt per news item, in two queries.

    The result is inference, kept apart from source facts; symbol candidates are
    unverified (their exchange follows the master, ``_candidate_instrument``) and
    rule relations stay in ``symbols``.  A candidate is named from the master
    (``listing`` listed or delisted) or else the newest TPEx emerging roster
    (``emerging``); a code neither names goes to ``hidden_symbol_candidates``
    and is not shown (#512): ``reason=code_ambiguous`` when the master has it on
    several rows and none on the written exchange, ``code_unknown`` otherwise.  Only the prompt version
    ``worker.news_llm`` writes now and the versions equivalent to it count
    (#308, #676): older versions never had its summary check, so an item
    without a done result of those versions (none yet, pending, stale, or
    ``rejected``) has no AI block on any page.  The newest equivalent version
    wins; ``theme_candidates`` is ``[]`` for news_v4, which asks for none, and
    the stored list for news_v3 (no page shows it since #676).
    """

    ids = [item.id for item in items]
    if not ids:
        return {}
    latest = news_done_results(db, ids, NEWS_PROMPT_VERSION)
    codes = {
        str(candidate.get("symbol", "")).partition(":")[2]
        for row in latest.values()
        for candidate in row.ai_symbol_candidates_json or []
    } - {""}
    listed: dict[str, list[tuple[str, str, str]]] = {}
    if codes:
        for exchange, symbol, name, status in db.execute(
            select(
                Instrument.exchange,
                Instrument.symbol,
                Instrument.name,
                Instrument.status,
            ).where(Instrument.symbol.in_(codes))
        ).all():
            listed.setdefault(symbol, []).append((exchange, name, status))
    emerging = _latest_emerging_names(db, codes - set(listed))
    # Every listed name, so a candidate's name inside a longer one does not count
    # (#465); cached until the master names change (#475).
    all_names = listed_name_keys(db) if codes else frozenset()
    texts = {item.id: source_text(item.title, item.summary) for item in items}
    result: dict[int, dict[str, Any]] = {}
    for news_id, row in latest.items():
        symbol_candidates = []
        hidden_candidates = []
        for candidate in row.ai_symbol_candidates_json or []:
            written, _, symbol = str(candidate.get("symbol", "")).partition(":")
            # Master first, then the newest emerging roster; a code neither
            # names is not shown and its reason is kept (#512): code_ambiguous
            # when the master has the code on several rows, none on the
            # written exchange, code_unknown when nothing has it.
            rows = listed.get(symbol, [])
            shown = _candidate_instrument(rows, written)
            if shown is None and symbol in emerging:
                shown = (written, emerging[symbol], "emerging")
            if shown is None:
                hidden_candidates.append(
                    {
                        "exchange": written,
                        "symbol": symbol,
                        "reason": "code_ambiguous" if rows else "code_unknown",
                    }
                )
                continue
            exchange, name, listing = shown
            symbol_candidates.append(
                {
                    "exchange": exchange,
                    "symbol": symbol,
                    "name": name,
                    "listing": listing,
                    "exchange_corrected": exchange != written,
                    "reason": candidate.get("reason"),
                    "confidence": candidate.get("confidence"),
                    "verified": False,
                    "source_check": check_candidate(
                        texts.get(news_id, ""), symbol, name, all_names
                    ),
                }
            )
        result[news_id] = {
            "inference": True,
            "status": row.llm_status,
            "summary": row.ai_summary,
            "symbol_candidates": symbol_candidates,
            "hidden_symbol_candidates": hidden_candidates,
            "candidate_check_version": CANDIDATE_CHECK_VERSION,
            "theme_candidates": row.ai_theme_candidates_json or [],
            "impact_direction": row.ai_impact_direction,
            "impact_scope": row.ai_impact_scope,
            "impact_rationale": row.ai_impact_rationale,
            "unsupported": row.ai_unsupported,
            "model": row.llm_model,
            "prompt_version": row.prompt_version,
            "input_hash": row.llm_input_hash,
            "generated_at": as_utc_datetime(row.llm_run_at),
        }
    return result


class _UtcNewsItem:
    """Read-only NewsItem view whose stored instants are aware UTC.

    Only the instant columns are converted.  ``event_date`` and the date-precision
    ``display_time`` are calendar dates and stay as stored.
    """

    _INSTANTS = frozenset({"published_at", "event_at", "collected_at"})

    def __init__(self, item: NewsItem) -> None:
        self._item = item

    def __getattr__(self, name: str) -> Any:
        value = getattr(self._item, name)
        return _utc_aware(value) if name in self._INSTANTS else value


def news_dict(
    db: Session,
    item: NewsItem,
    ai: dict[int, dict[str, Any]] | None = None,
    relations: NewsRelations | None = None,
) -> dict[str, Any]:
    # For a page of items pass ``ai`` from news_ai_map and ``relations`` from
    # news_relations; without them each item runs their queries again.
    if ai is None:
        ai = news_ai_map(db, [item])
    if relations is None:
        relations = news_relations(db, [item])
    event = relations.events.get(item.event_id)
    display_time, time_basis, time_precision = _news_time_view(db, item)
    time_consistency = getattr(item, "time_consistency", None) or "unverified"
    product_time = build_news_product_time(_UtcNewsItem(item), event=event)
    themes = []
    verified_theme_ids = _news_theme_ids(db, item, relations)
    for theme_id in verified_theme_ids:
        group = relations.themes.get(theme_id)
        if is_verified_theme(group):
            themes.append(
                {"theme_id": group.id, "display_name": _group_display_name(group)}
            )
    related_instruments: list[dict[str, str]] = []
    if event and event.instrument_id and time_consistency != "conflict":
        instrument = relations.instruments.get(event.instrument_id)
        if instrument and instrument.symbol in (item.symbols_json or []):
            related_instruments.append(
                {
                    "exchange": instrument.exchange,
                    "symbol": instrument.symbol,
                    "name": instrument.name,
                }
            )
    elif event is None and time_consistency != "conflict":
        # Media items store rule relations as ``exchange:symbol``.
        for value in item.symbols_json or []:
            exchange, _, symbol = str(value).partition(":")
            instrument = relations.listed.get((exchange, symbol))
            if instrument:
                related_instruments.append(
                    {
                        "exchange": instrument.exchange,
                        "symbol": instrument.symbol,
                        "name": instrument.name,
                    }
                )
    raw_payload = (
        relations.raw_payloads.get(item.raw_payload_id) if event is None else None
    )
    return {
        "id": str(item.id),
        "canonical_key": item.canonical_key,
        "dedupe_cluster_id": item.dedupe_cluster_id,
        "category": item.category,
        "source_kind": item.source_kind,
        "source_name": item.source_name,
        "source": {
            "name": item.source_name,
            "url": item.source_url,
            "url_kind": item.source_url_kind,
        },
        "source_item_id": item.source_item_id,
        "title": item.title,
        "summary": item.summary,
        "description": event.description if event else item.summary,
        "summary_preview": _summary_preview(item.summary),
        "language": item.language,
        "published_at": as_utc_datetime(item.published_at),
        "event_at": as_utc_datetime(item.event_at),
        "event_date": as_date(
            getattr(item, "event_date", None) or (event.event_date if event else None)
        ),
        # A date-precision display_time is a midnight placeholder, not an instant.
        "display_time": as_datetime(
            _utc_aware(display_time) if time_precision == "datetime" else display_time
        ),
        "time_basis": time_basis,
        "time_precision": time_precision,
        "time_consistency": time_consistency,
        "product_time": product_time,
        "response_generated_at": product_time["response_generated_at"],
        "collected_at": as_utc_datetime(item.collected_at),
        "symbols": item.symbols_json or [],
        "instruments": related_instruments,
        "themes": themes,
        "theme_ids": verified_theme_ids,
        "impact": {
            "scope": item.impact_scope,
            "direction": item.impact_direction,
            "rationale": item.impact_rationale,
            "method": item.impact_method,
            "confidence": item.confidence,
        },
        "impact_scope": item.impact_scope,
        "impact_direction": item.impact_direction,
        "confidence": item.confidence,
        "status": item.status,
        "content_hash": item.content_hash,
        "detail_url": f"/news/{item.id}",
        "ai": ai.get(item.id),
        "provenance": {
            "event_id": item.event_id,
            "raw_payload_id": item.raw_payload_id,
            "endpoint": event.endpoint
            if event
            else (raw_payload.endpoint if raw_payload else None),
            "data_as_of": event.data_as_of
            if event
            else (raw_payload.data_as_of if raw_payload else None),
        },
    }


_NEWS_SORT_DESCRIPTION = (
    "display_time_desc,time_basis_desc,time_precision_desc,canonical_key_desc,id_desc"
)


def signal_dict(
    db: Session, item: Signal, *, include_evidence: bool = True
) -> dict[str, Any]:
    instrument = db.get(Instrument, item.instrument_id)
    strategy = (
        db.get(StrategyVersion, item.strategy_version_id)
        if item.strategy_version_id
        else None
    )
    evidence = item.rule_evidence_json or {}
    level_semantics = build_level_semantics(
        strategy_name=strategy.name if strategy else None,
        strategy_version=strategy.version if strategy else None,
    )
    product_time = build_signal_product_time(item)
    payload = {
        "id": item.id,
        "signal_key": item.signal_key,
        "signal_date": as_date(item.signal_date),
        "instrument": instrument_dict(instrument),
        "status": item.status,
        "entry_type": item.entry_type,
        "reference_entry": item.reference_entry,
        "pullback_low": item.pullback_low,
        "pullback_high": item.pullback_high,
        "breakout_price": item.breakout_price,
        "invalid_price": item.invalid_price,
        "target_1": item.target_1,
        "target_2": item.target_2,
        "confidence": item.confidence,
        # Keep this compatibility field in compact responses too; consumers
        # must not need the audit-heavy evidence payload to avoid probability
        # language around the legacy numeric column.
        "confidence_semantics": signal_confidence_semantics(
            item.confidence,
            evidence,
            strategy_name=strategy.name if strategy else None,
            strategy_version=strategy.version if strategy else None,
        ),
        "level_semantics": level_semantics,
        "product_time": product_time,
        "response_generated_at": product_time["response_generated_at"],
        "rationale": item.rationale,
        "data_cutoff": item.data_cutoff,
        "source_report": item.source_report,
        "earliest_execution_date": as_date(item.earliest_execution_date),
        "execution_date": as_date(item.execution_date),
        "execution_price": item.execution_price,
        "data_quality": item.data_quality,
        "rule_evidence": canonical_evidence(evidence, level_semantics),
        "strategy": {
            "name": strategy.name,
            "version": strategy.version,
            "kind": strategy.kind,
            "canonical_config_snapshot": strategy.canonical_config_snapshot or {},
        }
        if strategy
        else None,
    }
    if not include_evidence:
        payload.pop("rule_evidence", None)
        if payload.get("strategy"):
            payload["strategy"].pop("canonical_config_snapshot", None)
    return payload


_ACTION_LIST_FIELDS = (
    "instrument",
    "as_of",
    "generated_at",
    "product_time",
    "response_generated_at",
    "level_semantics",
    "stop_price_semantics",
    "action_state",
    "action_label_zh",
    "display_action",
    "action_instruction",
    "display_instruction",
    "display_reasons",
    "primary_reason",
    "primary_levels",
    "data_status",
    "context_badges",
    "detail_url",
    "data_gap",
    # The causes of a data_insufficient summary (UI_COPY_SPEC §6.1): the list names an excluded ETF
    # category 「不適用」 and words its note from them (#524).
    "gap_reasons",
    "priority",
    "held",
    "position_quantity_status",
    "watchlisted",
    "current_price",
    "market_read",
    "price_as_of",
    "previous_close",
    "price_change",
    "price_change_pct",
    "price_change_status",
    "trigger_kind",
    "trigger_price",
    "entry_low",
    "entry_high",
    "invalid_price",
    "stop_price",
    "target_1",
    "target_2",
    "risk_reward",
    "earliest_execution_date",
    "primary_strategy",
    "alternative_strategies",
    "reasons",
    "conflicts",
    "data_quality",
    "blocking_reasons",
    "missing_data_priority",
    "theme_ids",
    "event_ids",
    "data_cutoff",
)


def compact_action_summary(item: dict[str, Any]) -> dict[str, Any]:
    """Strip audit-heavy fields from list/dashboard action projections."""

    payload = {key: item.get(key) for key in _ACTION_LIST_FIELDS if key in item}
    payload["reasons"] = list(payload.get("reasons") or [])[:3]
    payload["display_reasons"] = list(payload.get("display_reasons") or [])[:3]
    payload["missing_data_priority"] = list(payload.get("missing_data_priority") or [])[
        :4
    ]
    return payload


def compact_group_summary(
    group: ThemeGroup, score: GroupDailyScore | None, db: Session | None = None
) -> dict[str, Any]:
    """Keep the compatibility dashboard group field lightweight."""

    payload = score_dict(group, score, db)
    payload.pop("methodology", None)
    payload["candidates"] = list(payload.get("candidates") or [])[:4]
    payload["candidate_instruments"] = payload["candidate_instruments"][:4]
    return payload


def compact_theme_summary(
    group: ThemeGroup, score: GroupDailyScore | None, db: Session | None = None
) -> dict[str, Any]:
    """Return the dashboard theme card without research-detail methodology."""

    payload = theme_product_dict(group, score, db)
    payload.pop("methodology", None)
    payload["candidate_symbols"] = list(payload.get("candidate_symbols") or [])[:4]
    payload["candidate_instruments"] = payload["candidate_instruments"][:4]
    return payload


def action_list_rows(
    db: Session,
    as_of: date | None,
    *,
    held_only: bool = False,
    watchlist_only: bool = False,
    theme_id: str | None = None,
) -> tuple[list[ActionTierRow], set[int], set[int], dict[str, Any]]:
    """The action_tier_v1 projection narrowed by the research filters.

    Also returns where the tiers came from (``app.action_tier_store``).
    """

    rows, source = read_action_tier_rows(db, as_of)
    if not rows:
        return [], set(), set(), source
    held_ids, unknown_ids, _recorded_ids = position_holding_ids(db)
    theme_ids: set[int] | None = None
    if theme_id:
        effective_date = as_of or date.today()
        theme_ids = set(
            db.scalars(
                select(GroupMembership.instrument_id).where(
                    GroupMembership.group_id == theme_id,
                    GroupMembership.instrument_id.in_(
                        [row.instrument_id for row in rows]
                    ),
                    GroupMembership.valid_from <= effective_date,
                    (
                        GroupMembership.valid_to.is_(None)
                        | (GroupMembership.valid_to >= effective_date)
                    ),
                )
            ).all()
        )
    filtered = [
        row
        for row in rows
        if (not held_only or row.instrument_id in held_ids)
        and (not watchlist_only or row.watchlisted)
        and (theme_ids is None or row.instrument_id in theme_ids)
    ]
    return filtered, held_ids, unknown_ids, source


def order_holdings(
    db: Session, as_of: date | None, rows: list[ActionTierRow]
) -> dict[int, dict[str, Any]]:
    """Build the holdings' summaries and sort tier 0 by their action state.

    Returns the built summaries by instrument id so a page reuses them; rows
    of other tiers keep their order and are not built here.
    """

    holdings = [row.instrument_id for row in rows if row.tier == 0]
    if not holdings:
        return {}
    built = {
        item["instrument"]["id"]: item
        for item in build_action_summaries(db, as_of, instrument_ids=holdings)
    }
    for row in rows:
        if row.tier == 0 and row.instrument_id in built:
            row.holding_state = built[row.instrument_id].get("action_state")
    rows.sort(key=action_tier_sort_key)
    return built


def summaries_in_order(
    db: Session,
    as_of: date | None,
    ids: list[int],
    built: dict[int, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Summaries of ``ids`` in that order, building only those not in ``built``."""

    built = dict(built or {})
    missing = [item_id for item_id in ids if item_id not in built]
    if missing:
        for item in build_action_summaries(db, as_of, instrument_ids=missing):
            built[item["instrument"]["id"]] = item
    return [built[item_id] for item_id in ids if item_id in built]


ACTION_TIER_SORT = f"{ACTION_TIER_VERSION}: tier asc; " + "; ".join(
    f"{tier.tier} {tier.key}: "
    + ", ".join(
        f"holding_state ({' > '.join(HOLDING_STATE_ORDER)})"
        if field == "holding_state"
        else field
        for field in tier.order
    )
    for tier in ACTION_TIERS
)


def action_tier_summary(
    base: list[ActionTierRow],
    listed: list[ActionTierRow],
    view: str,
    include_etf: bool,
) -> dict[str, Any]:
    """Counts of the projection for the page header (UI_COPY_SPEC §5)."""

    shown = {tier.tier: 0 for tier in ACTION_TIERS}
    for row in listed:
        shown[row.tier] += 1
    hidden = {"etf": 0, "observation": 0, "data_insufficient": 0}
    for row in base:
        reason = action_view_hidden_reason(row, view, include_etf)
        if reason is not None:
            hidden[reason] = hidden.get(reason, 0) + 1
    return {
        "tier_version": ACTION_TIER_VERSION,
        # Tier 2's 「未進今日候選前 N」 (UI_COPY_SPEC §6).
        "candidate_list_size": CANDIDATE_SCORE["list_size"]["maximum"],
        "view": view,
        "include_etf": include_etf,
        "tiers": [
            {
                "tier": tier.tier,
                "key": tier.key,
                "label": tier.label,
                "stock": sum(row.tier == tier.tier and not row.is_etf for row in base),
                "etf": sum(row.tier == tier.tier and row.is_etf for row in base),
                "shown": shown[tier.tier],
            }
            for tier in ACTION_TIERS
        ],
        "hidden": hidden,
        "views": {
            name: sum(
                action_view_hidden_reason(row, name, include_etf) is None
                for row in base
            )
            for name in ACTION_VIEWS
        },
        # ETFs that 含 ETF adds to (or, when on, has added to) this view.
        "etf": sum(
            row.is_etf
            and action_view_hidden_reason(row, view, True) is None
            and action_view_hidden_reason(row, view, False) == "etf"
            for row in base
        ),
    }


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "taiwan-stock-research"}


def _dashboard_run(db: Session) -> tuple[Any, date | None, Any, str | None]:
    """The run behind the market data date, shared by /dashboard and /data-date.

    Returns (latest successful official run, its as_of, the run shown — that
    run or else the newest attempt, verified as_of string or None).
    """
    # The latest successful run (Issue #249: a newer holiday "skipped" run must
    # not blank as_of); the newest attempt only when none has succeeded.
    official_run, official_as_of = latest_official_as_of(db)
    run = official_run or latest_official_attempt(db)
    # A failed official run has no verified market date.  Do not surface an
    # older bar as though it belonged to this run.
    verified_as_of = run.data_as_of[:10] if run and run.data_as_of else None
    return official_run, official_as_of, run, verified_as_of


@router.get("/data-date")
def data_date(db: Session = Depends(get_db)) -> dict[str, Any]:
    """The navbar's data date alone: the same ``as_of`` as /dashboard (#601)."""
    return {"as_of": _dashboard_run(db)[3]}


# Dashboard sections the home page does not read (#601).
DASHBOARD_INCLUDES = frozenset({"groups", "signals"})


def _home_header(
    db: Session,
    groups_count: int,
    dashboard_run: tuple[Any, date | None, Any, str | None] | None = None,
) -> dict[str, Any]:
    """The home header's fields, shared by /dashboard and /home/summary (#1665).

    Every key here is a top-level key of both responses, with the same value.
    ``dashboard_run`` is ``_dashboard_run(db)`` when the caller has it already.
    """

    # Current instruments only: a delisted or moved one keeps its history but
    # is not part of today's market (Issue #212).
    instruments_count = (
        db.scalar(
            select(func.count(Instrument.id)).where(
                Instrument.instrument_type.not_in(NON_SECURITY_TYPES),
                Instrument.status == "active",
            )
        )
        or 0
    )
    # The daily's stored count plus the bars added since (#1665): the whole
    # table count took 0.3 to 0.8 seconds on the production copy.
    bars_count, bars_source = market_bars_count(db)
    _official_run, _official_as_of, run, verified_as_of = (
        dashboard_run or _dashboard_run(db)
    )
    if run:
        mode = "official" if run.status == "success" else "official_partial"
        source_label = "TWSE/TPEx official feeds"
        scan_scope = (
            "official universe; only rows with complete source data are actionable"
        )
        source_label_zh = "TWSE／TPEx 官方資料"
        scan_scope_label = "官方標的範圍；只有資料完整的項目可進入行動摘要"
    else:
        mode = "no_data"
        source_label = "no configured official collection"
        scan_scope = "no market scan has completed"
        source_label_zh = "尚無已驗證的官方資料"
        scan_scope_label = "尚無已完成的官方市場資料擷取"
    return {
        # An older row with a newer date must not make an official run
        # appear current.  Prefer the run's verified data_as_of when present.
        "as_of": verified_as_of,
        "mode": mode,
        "scan_scope": scan_scope,
        "scan_scope_label": scan_scope_label,
        "market": {
            "instruments": instruments_count,
            "bars": bars_count,
            "groups": groups_count,
            "source": source_label,
            "source_label": source_label_zh,
        },
        "data_quality": {
            "latest_run": run.status if run else "not_started",
            "latest_run_source": run.source if run else None,
            "latest_run_date": as_date(run.run_date) if run else None,
            "latest_run_records": run.records if run else 0,
            "data_as_of": run.data_as_of if run else None,
            "error": run.error if run else None,
            "updated_at": as_utc_datetime(run.updated_at) if run else None,
        },
        "market_overview": market_overview(db, verified_as_of),
        # Stored daily count or a live one, and why (#1665).
        "market_bars_source": bars_source,
    }


def _active_groups_count(db: Session) -> int:
    return int(
        db.scalar(select(func.count(ThemeGroup.id)).where(ThemeGroup.active.is_(True)))
        or 0
    )


@router.get("/home/summary")
def home_summary(db: Session = Depends(get_db)) -> dict[str, Any]:
    """The home header and market line alone (#1665): what /dashboard gives
    them, without its themes, actions and signal counts.  Read only."""

    return _home_header(db, _active_groups_count(db))


def home_holding_actions(db: Session, as_of: date | None) -> list[dict[str, Any]]:
    """Every holding's compact summary in tier-0 order (/dashboard's
    ``holding_actions``).  Holdings are tier 0 whatever the day's tiers say
    (``compose_action_tier_rows``), so the day's tiers are not read."""

    rows = [row for row in compose_action_tier_rows(db, {}) if row.tier == 0]
    holdings = order_holdings(db, as_of, rows)
    return [
        compact_action_summary(holdings[row.instrument_id])
        for row in rows
        if row.instrument_id in holdings
    ]


@router.get("/home/holdings")
def home_holdings(db: Session = Depends(get_db)) -> dict[str, Any]:
    """The holding-risk alert's data alone (#1665).  Read only."""

    _official_run, official_as_of, _run, verified_as_of = _dashboard_run(db)
    return {
        "as_of": verified_as_of,
        "holding_actions": home_holding_actions(db, official_as_of),
    }


@router.get("/dashboard")
def dashboard(
    db: Session = Depends(get_db), include: IncludeQuery = None
) -> dict[str, Any]:
    sections = _include_set(include or [], DASHBOARD_INCLUDES)
    # A read only (#1665): no section reads the news projection, and the
    # writers project before their own commit (#476), so the GET writes nothing.
    groups = db.scalars(select(ThemeGroup).where(ThemeGroup.active.is_(True))).all()
    dashboard_run = _dashboard_run(db)
    official_run, official_as_of, _run, _verified_as_of = dashboard_run
    header = _home_header(db, len(groups), dashboard_run)
    status_rows = db.execute(
        select(Signal.status, func.count(Signal.id))
        # The ids from the signal_key index, then the status index alone: a
        # filter on the key itself makes SQLite read every row (#484 review).
        .where(Signal.id.in_(product_signal_ids()))
        .group_by(Signal.status)
    ).all()

    product_scores = (
        scores_as_of(db, official_as_of)
        if official_run and official_run.status == "success"
        else {}
    )
    product_themes = [
        compact_theme_summary(group, product_scores.get(group.id), db)
        for group in groups
        if _product_group_taxonomy_verified(db, group, official_as_of)
    ]
    product_themes.sort(
        key=lambda item: (
            not item["qualified"],
            item["rank"] is None,
            item["rank"] or 999,
            item["display_name"],
        )
    )
    product_themes = product_themes[:8]
    # Build only the compact first page for the home dashboard.  Full
    # strategies/evidence/coverage are reserved for stock/action detail.
    tier_rows, tier_source = read_action_tier_rows(db, official_as_of)
    # Every holding is built, not only the first page: the holding-risk line
    # counts all of them (#297 review L1).
    holdings = order_holdings(db, official_as_of, tier_rows)
    action_rows = summaries_in_order(
        db, official_as_of, [row.instrument_id for row in tier_rows[:8]], holdings
    )
    actionable = [
        item
        for item in action_rows
        if item["action_state"] not in {"data_insufficient", "no_condition"}
    ]
    display_actions = [
        item
        for item in action_rows
        if item["action_state"] != "data_insufficient"
        or item.get("held") is True
        or item.get("position_quantity_status") == "unknown"
    ]
    payload: dict[str, Any] = {
        # as_of, mode, scan_scope(_label), market, data_quality,
        # market_overview and market_bars_source: /home/summary's (#1665).
        **header,
        "signal_status_counts": {status: count for status, count in status_rows},
        # Product IA read model.  Legacy fields above remain for compatibility
        # with the Phase 1 research surface.
        "themes": product_themes,
        "candidates": [compact_action_summary(item) for item in actionable[:8]],
        "actions": [compact_action_summary(item) for item in display_actions[:8]],
        "holding_actions": [
            compact_action_summary(holdings[row.instrument_id])
            for row in tier_rows
            if row.instrument_id in holdings
        ],
        "action_counts": {
            "total": len(tier_rows),
            "actionable": len(actionable),
            "data_insufficient": sum(
                item["action_state"] == "data_insufficient" for item in action_rows
            ),
            "held": sum(item.get("held") is True for item in action_rows),
            "held_unknown": sum(
                item.get("position_quantity_status") == "unknown"
                for item in action_rows
            ),
            "scope": "compact_first_page",
        },
        # Stored daily tiers or a live computation, and why (#476).
        "action_tier_source": tier_source,
        "empty_states": {
            "themes": "目前沒有同時達到完整資料與至少 3 檔成員的熱門族群"
            if not any(item["qualified"] for item in product_themes)
            else None,
            "actions": "目前沒有資料完整的可執行條件；請查看缺少資料與補齊優先級"
            if not actionable
            else None,
        },
    }
    if "groups" in sections:
        scores = latest_scores(db)
        group_rows = [
            compact_group_summary(group, scores.get(group.id), db) for group in groups
        ]
        group_rows.sort(
            key=lambda item: (item["rank"] is None, item["rank"] or 999, item["name"])
        )
        payload["groups"] = group_rows
    if "signals" in sections:
        signal_rows = db.scalars(
            select(Signal)
            .where(product_signal())
            .order_by(desc(Signal.signal_date), desc(Signal.id))
            .limit(8)
        ).all()
        payload["signals"] = [
            signal_dict(db, item, include_evidence=False) for item in signal_rows
        ]
    return payload


def _made_news_page(
    db: Session,
    *,
    after: tuple[Any, ...] | None,
    limit: int,
    q: str | None,
    category: str | None,
    symbol: str | None,
    theme_id: str | None,
    source_kind: str | None,
    impact_direction: str | None,
    time_consistency: str | None,
    verified_only: bool,
    watchlist_only: bool,
) -> tuple[list[int], bool, int]:
    """One page of a list that is not stored: filtered, deduplicated and counted now."""

    wanted = symbol.strip() if symbol else ""
    filters: dict[str, Any] = {
        "after": after,
        "limit": limit,
        "q": q,
        "category": category,
        "wanted": wanted,
        "theme_id": theme_id,
        "source_kind": source_kind,
        "impact_direction": impact_direction,
        "time_consistency": time_consistency,
        "verified_only": verified_only,
        # The watchlist is read once for the whole list, never per item (#523).
        "watched": _watchlist_symbol_keys(db) if watchlist_only else None,
    }
    # The items of a few stocks are found from their codes, not among all the news (#1978).
    # A theme starts from its own few items already.
    if (wanted or watchlist_only) and not theme_id:
        version = current_version(db)
        if version is not None:
            codes = codes_containing(db, wanted) if wanted else filters["watched"]
            if impact_direction or time_consistency or (q and q.strip()):
                # Not kept with the codes: these items are read whole.
                page = _filtered_news_page(db, codes=codes, **filters)
            else:
                page = listed_page(
                    db,
                    listed_with_codes(
                        codes,
                        category=category,
                        source_kind=source_kind,
                        also=filters["watched"] if wanted else None,
                    ),
                    after=after,
                    limit=limit,
                )
            # Several statements: news written between them is in one and not in another.
            # The version is still the same when nothing was.
            if current_version(db) == version:
                return page
    return _filtered_news_page(db, codes=None, **filters)


def _filtered_news_page(
    db: Session,
    *,
    codes: Iterable[str] | None,
    after: tuple[Any, ...] | None,
    limit: int,
    q: str | None,
    category: str | None,
    wanted: str,
    theme_id: str | None,
    source_kind: str | None,
    impact_direction: str | None,
    time_consistency: str | None,
    verified_only: bool,
    watched: set[str] | None,
) -> tuple[list[int], bool, int]:
    """The page from the items of the stored ``codes``, or with None from all the news."""

    def plain(column: Any) -> Any:
        # Off the index of the tab as well: the codes keep fewer.
        if codes is None:
            return column
        return literal_column(f"+news_items.{column.name}")

    if time_consistency == "conflict":
        # Quarantined chronology is intentionally opt-in.  It remains
        # addressable for audit, but never enters the default product feed.
        query = select(NewsItem).where(NewsItem.time_consistency == "conflict")
    else:
        # Nearly every item is active: from the index of status SQLite reads all the news to
        # keep one tab or a few stocks. The plus keeps it off that index (#1961, #1978).
        status: Any = NewsItem.status
        if (category or source_kind or codes is not None) and not theme_id:
            status = literal_column("+news_items.status")
        query = select(NewsItem).where(status == "active")
        query = query.where(
            or_(
                NewsItem.time_consistency.is_(None),
                NewsItem.time_consistency != "conflict",
            )
        )
        if time_consistency:
            query = query.where(NewsItem.time_consistency == time_consistency)
    if category:
        query = query.where(plain(NewsItem.category) == category)
    if source_kind:
        query = query.where(plain(NewsItem.source_kind) == source_kind)
    if impact_direction:
        query = query.where(NewsItem.impact_direction == impact_direction)
    if theme_id:
        query = query.where(theme_news_condition(db, theme_id))
    if codes is not None:
        query = query.where(news_with_codes(codes))
    if wanted and codes is None:
        query = query.where(symbol_news_condition(wanted))
    if q and q.strip():
        query = query.where(text_news_condition(q.strip().casefold()))
    # NEWS_SPEC §6: the verified relations are symbols_json, the same list the
    # card's tags come from (instruments, or the bare codes as a fallback).
    if watched is not None:
        if wanted or codes is None:
            query = query.where(watched_news_condition(watched))
    elif verified_only:
        query = query.where(related_news_condition())
    # Use the persisted/derived immutable key for both ordering and paging.
    # This is deliberately a keyset comparison; an offset cursor would shift
    # when a newly collected event arrives ahead of the current page.
    return news_list_page(
        db,
        query,
        after=after,
        limit=limit,
        basis_rank=_NEWS_TIME_BASIS_RANK,
        precision_rank=_NEWS_TIME_PRECISION_RANK,
    )


@router.get("/news")
def news(
    cursor: str | None = Query(default=None),
    limit: int = Query(default=25, ge=1, le=MAX_PAGE_SIZE),
    q: str | None = Query(default=None),
    category: str | None = None,
    symbol: str | None = None,
    theme_id: str | None = None,
    source_kind: str | None = None,
    impact_direction: str | None = None,
    time_consistency: str | None = Query(default=None),
    verified_only: bool = False,
    watchlist_only: bool = False,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    # Existing official Events may predate the product projection.  Refreshing
    # this read model is idempotent and keeps the API useful after migration.
    if ensure_news_projection(db):
        db.commit()
    after = _decode_news_cursor(cursor)
    page = None
    if not (
        theme_id
        or impact_direction
        or time_consistency
        or watchlist_only
        or (symbol and symbol.strip())
        or (q and q.strip())
    ):
        # A tab as the news page opens it: its list is stored (#1978).
        scope = stored_scope(
            category=category, source_kind=source_kind, verified_only=verified_only
        )
        if scope is not None:
            page = stored_page(db, scope, after=after, limit=limit)
    if page is None:
        # Any other filter, or lists that are older than the news.
        page = _made_news_page(
            db,
            after=after,
            limit=limit,
            q=q,
            category=category,
            symbol=symbol,
            theme_id=theme_id,
            source_kind=source_kind,
            impact_direction=impact_direction,
            time_consistency=time_consistency,
            verified_only=verified_only,
            watchlist_only=watchlist_only,
        )
    page_ids, has_more, total = page
    items_by_id = {
        item.id: item
        for item in db.scalars(select(NewsItem).where(NewsItem.id.in_(page_ids)))
    }
    page = [items_by_id[item_id] for item_id in page_ids if item_id in items_by_id]
    run, _as_of = latest_official_as_of(db)
    ai_by_id = news_ai_map(db, page)
    relations = news_relations(db, page)
    return {
        "items": [news_dict(db, item, ai_by_id, relations) for item in page],
        "meta": {
            "limit": limit,
            "next_cursor": _encode_news_cursor(db, page[-1])
            if has_more and page
            else None,
            "has_more": has_more,
            "sort": _NEWS_SORT_DESCRIPTION,
            "data_as_of": run.data_as_of if run else None,
            "total": total,
        },
    }


@router.get("/news/{news_id}")
def news_detail(news_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Return one active projected official event with full audit context."""

    if ensure_news_projection(db):
        db.commit()
    item = db.get(NewsItem, news_id)
    if not item or (item.status != "active" and item.time_consistency != "conflict"):
        raise HTTPException(status_code=404, detail="news item not found")
    return news_dict(db, item)


BOARD_COMPONENTS = (
    "relative_return",
    "breadth",
    "volume_strength",
    "institutional_flow",
    "catalyst",
)
BOARD_QUALITIES = ("complete", "partial")
BOARD_TREND_SESSIONS = 20
LEGACY_BOARD_ORDER = {"industry": 0, "theme": 1}
BOARD_EMPTY_MESSAGES = {
    "no_official_run": "尚無成功的官方資料擷取，無法提供族群榜。",
    "no_board_scores": "此榜尚未計算；需先以 analyze 或 daily 產生族群分數。",
    "no_scores_for_date": "該日沒有此榜的族群分數（非交易日或尚未計算）。",
    "no_ranked_groups": "該日沒有達到至少 3 檔有效成員且資料足以計分的族群。",
}


def _finite_or_none(value: Any) -> float | None:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
    ):
        return None
    return float(value)


def _theme_evidence(membership: GroupMembership) -> dict[str, Any]:
    return {"theme_evidence": parse_membership_source(membership.source)}


def _board_item(
    db: Session, group: ThemeGroup, score: GroupDailyScore
) -> dict[str, Any]:
    details = _score_details(score)
    normalized = details.get("normalized_values")
    normalized = normalized if isinstance(normalized, dict) else {}
    member_count = details.get("member_count")
    return {
        "theme_id": group.id,
        "display_name": _group_display_name(group),
        "description": _safe_group_description(group, score),
        "board": details.get("board"),
        "rank": score.rank,
        "score": score.score,
        "quality": score.data_quality,
        "components": {
            key: _finite_or_none(normalized.get(key)) for key in BOARD_COMPONENTS
        },
        "relative_returns": {
            "1d": score.relative_return_1d,
            "5d": score.relative_return_5d,
            "20d": score.relative_return_20d,
        },
        "eligible_members": score.eligible_members,
        "member_count": member_count if type(member_count) is int else None,
        "trading_date": as_date(score.trading_date),
        "candidate_symbols": _candidate_symbols(score),
        **_public_candidate_identity(db, group, score),
    }


def _board_ranking(
    db: Session, board: str, requested_date: date | None, limit: int
) -> dict[str, Any]:
    """One board's ranked groups for one score date (latest official date by default)."""

    run, as_of = latest_official_as_of(db)
    meta: dict[str, Any] = {
        "board": board,
        "requested_date": as_date(requested_date),
        "trading_date": None,
        "data_as_of": run.data_as_of if run else None,
        "limit": limit,
        "total": 0,
        "sort": "rank asc",
        "empty_reason": None,
        "empty_message": None,
    }

    def empty(reason: str) -> dict[str, Any]:
        return {
            "items": [],
            "meta": {
                **meta,
                "empty_reason": reason,
                "empty_message": BOARD_EMPTY_MESSAGES[reason],
            },
        }

    board_filter = (
        func.sl_json(GroupDailyScore.details_json, type_=JSON)["board"].as_string()
        == board
    )
    if run is None or run.status != "success" or as_of is None:
        return empty("no_official_run")
    if requested_date is not None:
        score_date = requested_date
    else:
        score_date = db.scalar(
            select(func.max(GroupDailyScore.trading_date)).where(
                GroupDailyScore.trading_date <= as_of, board_filter
            )
        )
        if score_date is None:
            return empty("no_board_scores")
    meta["trading_date"] = as_date(score_date)
    rows = db.execute(
        select(ThemeGroup, GroupDailyScore)
        .join(GroupDailyScore, GroupDailyScore.group_id == ThemeGroup.id)
        .where(
            ThemeGroup.active.is_(True),
            GroupDailyScore.trading_date == score_date,
            board_filter,
        )
    ).all()
    if not rows:
        return empty("no_scores_for_date")
    ranked = [
        (group, score)
        for group, score in rows
        if score.rank is not None
        and score.score is not None
        and score.data_quality in BOARD_QUALITIES
        and _product_group_taxonomy_verified(db, group, score_date)
    ]
    if not ranked:
        return empty("no_ranked_groups")
    ranked.sort(key=lambda pair: (pair[1].rank, pair[0].id))
    meta["total"] = len(ranked)
    return {
        "items": [_board_item(db, group, score) for group, score in ranked[:limit]],
        "meta": meta,
    }


@router.get("/themes")
def themes(
    q: str | None = Query(default=None),
    leaderboard: str | None = None,
    only_qualified: bool = True,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    board: Literal["industry", "theme"] | None = None,
    score_date: date | None = Query(default=None, alias="date"),
    limit: int = Query(default=10, ge=1, le=MAX_PAGE_SIZE),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if board is not None:
        # Board mode: ranked industries or themes for one date, Top N.
        return _board_ranking(db, board, score_date, limit)
    run, as_of = latest_official_as_of(db)
    score_rows = scores_as_of(db, as_of) if run and run.status == "success" else {}
    rows: list[dict[str, Any]] = []
    board_order: dict[str, int] = {}
    for group in db.scalars(
        select(ThemeGroup).where(ThemeGroup.active.is_(True))
    ).all():
        if not _product_group_taxonomy_verified(db, group, as_of):
            continue
        score = score_rows.get(group.id)
        item = theme_product_dict(group, score, db)
        # Industry and theme ranks are separate boards: list industries first.
        board_order[group.id] = LEGACY_BOARD_ORDER.get(
            _score_details(score).get("board") or _group_board(group), 2
        )
        if only_qualified and not item["qualified"]:
            continue
        if leaderboard and item.get("leaderboard") != leaderboard:
            continue
        if q and q.strip():
            needle = q.strip().casefold()
            haystack = " ".join(
                str(item.get(field) or "")
                for field in (
                    "theme_id",
                    "display_name",
                    "description",
                    "category",
                    "leaderboard",
                )
            ).casefold()
            if needle not in haystack:
                continue
        rows.append(item)
    rows.sort(
        key=lambda item: (
            not item["qualified"],
            board_order[item["theme_id"]],
            item["rank"] is None,
            item["rank"] or 999,
            item["display_name"],
        )
    )
    total = len(rows)
    start = (page - 1) * page_size
    return _directory_response(
        rows[start : start + page_size],
        page=page,
        page_size=page_size,
        total=total,
        q=q,
        data_as_of=run.data_as_of if run else (as_of.isoformat() if as_of else None),
        sort="qualified desc, board (industry, theme, other) asc, rank asc, display_name asc",
    )


@router.get("/themes/{theme_id}")
def theme_detail(theme_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    group = db.get(ThemeGroup, theme_id)
    if not group:
        raise HTTPException(status_code=404, detail="theme not found")
    run, as_of = latest_official_as_of(db)
    official = bool(run and run.status == "success" and as_of)
    score = scores_as_of(db, as_of).get(theme_id) if official else None
    trend_rows = (
        db.scalars(
            select(GroupDailyScore)
            .where(
                GroupDailyScore.group_id == theme_id,
                GroupDailyScore.trading_date <= as_of,
            )
            .order_by(desc(GroupDailyScore.trading_date))
            .limit(BOARD_TREND_SESSIONS)
        ).all()
        if official
        else []
    )
    effective_date = as_of or date.today()
    member_rows = db.execute(
        select(GroupMembership, Instrument)
        .join(Instrument, Instrument.id == GroupMembership.instrument_id)
        .where(
            GroupMembership.group_id == theme_id,
            GroupMembership.valid_from <= effective_date,
            (
                GroupMembership.valid_to.is_(None)
                | (GroupMembership.valid_to >= effective_date)
            ),
            Instrument.status == "active",
        )
        .order_by(Instrument.exchange, Instrument.symbol)
    ).all()
    return {
        "theme": theme_product_dict(group, score, db),
        "members_total": len(member_rows),
        "members_truncated": len(member_rows) > MAX_PAGE_SIZE,
        "members_endpoint": f"/api/themes/{theme_id}/members",
        "board": _score_details(score).get("board") or _group_board(group),
        "methodology": _score_details(score).get("methodology", {}),
        "data_as_of": run.data_as_of if run else (as_of.isoformat() if as_of else None),
        "trend": [
            {
                "trading_date": as_date(row.trading_date),
                "score": row.score,
                "rank": row.rank,
                "quality": row.data_quality,
                "eligible_members": row.eligible_members,
            }
            for row in reversed(trend_rows)
        ],
        "members_as_of": as_date(effective_date),
        "members": [
            {
                "exchange": instrument.exchange,
                "symbol": instrument.symbol,
                "name": instrument.name,
                "instrument_type": instrument.instrument_type,
                "role": membership.role,
                "valid_from": as_date(membership.valid_from),
                "valid_to": as_date(membership.valid_to),
                **_theme_evidence(membership),
            }
            # At most one page inline; the full list is members_endpoint.
            for membership, instrument in member_rows[:MAX_PAGE_SIZE]
        ],
    }


@router.get("/themes/{theme_id}/members")
def theme_members(
    theme_id: str,
    q: str | None = Query(default=None),
    # turnover, change_pct, return_5d, return_20d, price, name or symbol (#280).
    sort: str = Query(default="symbol"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    group = db.get(ThemeGroup, theme_id)
    if not group:
        raise HTTPException(status_code=404, detail="theme not found")
    run, as_of = latest_official_as_of(db)
    effective_date = as_of or date.today()
    memberships = db.execute(
        select(GroupMembership, Instrument)
        .join(Instrument, Instrument.id == GroupMembership.instrument_id)
        .where(
            GroupMembership.group_id == theme_id,
            GroupMembership.valid_from <= effective_date,
            (
                GroupMembership.valid_to.is_(None)
                | (GroupMembership.valid_to >= effective_date)
            ),
            Instrument.status == "active",
        )
    ).all()
    score = (
        scores_as_of(db, as_of).get(theme_id)
        if run and run.status == "success"
        else None
    )
    ids = [instrument.id for _membership, instrument in memberships]
    context = member_context(db, as_of, score, ids)
    bars = latest_bars(db, ids, effective_date)
    members: list[dict[str, Any]] = []
    for membership, instrument in memberships:
        if (
            q
            and q.strip()
            and q.strip().casefold()
            not in f"{instrument.symbol} {instrument.name}".casefold()
        ):
            continue
        latest_bar = bars.get(instrument.id)
        members.append(
            {
                **(instrument_dict(instrument) or {}),
                "role": membership.role,
                "confidence": membership.confidence,
                "valid_from": as_date(membership.valid_from),
                "valid_to": as_date(membership.valid_to),
                **_theme_evidence(membership),
                "latest_bar": bar_dict(latest_bar),
                **member_columns(db, instrument, latest_bar, context),
            }
        )
    sort_members(members, sort)
    total = len(members)
    start = (page - 1) * page_size
    return {
        "theme": theme_product_dict(group, score, db),
        "members_as_of": as_date(effective_date),
        **_directory_response(
            members[start : start + page_size],
            page=page,
            page_size=page_size,
            total=total,
            q=q,
            data_as_of=run.data_as_of
            if run
            else (as_of.isoformat() if as_of else None),
            sort=sort,
        ),
    }


# GET /stocks reads the page's decision data in one batch (#1664); STOCK_STOCKS_BATCH=off
# goes back to one read per row (docs/ops/SETUP.md).
STOCKS_BATCH = stocks_batch_enabled()

# Directory order (#602): ordinary stocks first, then ETFs and new listings.
STOCK_TYPE_ORDER = ("stock", "etf", "ipo")
StockSort = Literal["type", "symbol", "name", "close_desc", "close_asc"]


def _latest_close_key(as_of: date | None) -> Any:
    """The close of each instrument's newest bar on or before ``as_of``.

    One index seek per instrument (the unique (instrument_id, trading_date)
    index of market_bars; #1442 dropped ix_market_bar_instrument_date).  A
    newest bar the decision cannot read (no positive close, no source or an
    unknown suspension flag) has no price on the page, so it has no key here
    either rather than falling back to an older bar.
    """

    bar = select(
        case(
            (
                and_(
                    MarketBar.close > 0,
                    MarketBar.source.is_not(None),
                    MarketBar.is_suspended.in_((0, 1)),
                ),
                MarketBar.close,
            ),
            else_=None,
        )
    ).where(MarketBar.instrument_id == Instrument.id)
    if as_of is not None:
        bar = bar.where(MarketBar.trading_date <= as_of)
    return (
        bar.order_by(desc(MarketBar.trading_date), desc(MarketBar.id))
        .limit(1)
        .correlate(Instrument)
        .scalar_subquery()
    )


def _stock_order(sort: str, as_of: date | None) -> tuple[Any, ...]:
    """Every order ends with exchange and id, so pages never repeat or skip."""

    unique = (Instrument.exchange, Instrument.id)
    if sort == "symbol":
        return (Instrument.symbol, *unique)
    if sort == "name":
        return (Instrument.name, Instrument.symbol, *unique)
    if sort in {"close_desc", "close_asc"}:
        close = _latest_close_key(as_of)
        value = desc(close) if sort == "close_desc" else close
        return (close.is_(None), value, Instrument.symbol, *unique)
    type_rank = case(
        *(
            (Instrument.instrument_type == name, rank)
            for rank, name in enumerate(STOCK_TYPE_ORDER)
        ),
        else_=len(STOCK_TYPE_ORDER),
    )
    return (type_rank, Instrument.symbol, *unique)


@router.get("/stocks")
def stocks(
    q: SearchQuery = None,
    exchange: str | None = None,
    instrument_type: str | None = None,
    theme_id: str | None = None,
    watchlist_only: bool = False,
    sort: StockSort = "type",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    run, as_of = latest_official_as_of(db)
    query = select(Instrument).where(
        Instrument.status == "active",
        Instrument.instrument_type.not_in(NON_SECURITY_TYPES),
    )
    term = _search_term(q)
    if term:
        query = query.where(_contains_text(term, Instrument.symbol, Instrument.name))
    if exchange:
        query = query.where(Instrument.exchange == exchange)
    if instrument_type:
        query = query.where(Instrument.instrument_type == instrument_type)
    if watchlist_only:
        query = query.where(Instrument.is_watchlisted.is_(True))
    if theme_id:
        effective_date = as_of or date.today()
        # IN rather than a join: no DISTINCT next to the sort expressions.
        query = query.where(
            Instrument.id.in_(
                select(GroupMembership.instrument_id).where(
                    GroupMembership.group_id == theme_id,
                    GroupMembership.valid_from <= effective_date,
                    (
                        GroupMembership.valid_to.is_(None)
                        | (GroupMembership.valid_to >= effective_date)
                    ),
                )
            )
        )
    rows, total = _paginate_query(
        db,
        query,
        page=page,
        page_size=page_size,
        order_by=_stock_order(sort, as_of),
    )
    summaries = (
        build_decision_summaries(db, rows, as_of)
        if STOCKS_BATCH
        else [build_decision_summary(db, instrument, as_of) for instrument in rows]
    )
    items = []
    for instrument, summary in zip(rows, summaries, strict=True):
        items.append(
            {
                "instrument": instrument_dict(instrument),
                "latest_price": summary.get("current_price"),
                "price_as_of": summary.get("price_as_of"),
                "action_state": summary.get("action_state"),
                "action_label_zh": summary.get("action_label_zh"),
                "data_quality": summary.get("data_quality"),
                # The first gap only: the directory shows it under 資料不足
                # (#602); the stock page reads the full list from its own GET.
                "missing_data_priority": summary.get("missing_data_priority", [])[:1],
            }
        )
    return _directory_response(
        items,
        page=page,
        page_size=page_size,
        total=total,
        q=q,
        data_as_of=run.data_as_of if run else (as_of.isoformat() if as_of else None),
        sort=sort,
    )


def _stock_cutoff(
    db: Session, instrument: Instrument, requested: date | None
) -> date | None:
    """Default to the latest stored market date; an explicit date is never advanced.

    A stock with no prices falls back to the latest date of its other stored records.
    """
    if requested is not None:
        return requested
    latest_bar = db.scalar(
        select(func.max(MarketBar.trading_date)).where(
            MarketBar.instrument_id == instrument.id
        )
    )
    if latest_bar is not None:
        return latest_bar
    observed = [
        db.scalar(select(func.max(field)).where(model.instrument_id == instrument.id))
        for model, field in (
            (Signal, Signal.signal_date),
            (TechnicalFeature, TechnicalFeature.trading_date),
            (ChipSnapshot, ChipSnapshot.trading_date),
            (Event, Event.event_date),
            (CorporateAction, CorporateAction.action_date),
            (
                FundamentalSnapshot,
                func.coalesce(
                    FundamentalSnapshot.announcement_date,
                    FundamentalSnapshot.period_end,
                ),
            ),
        )
    ]
    return max((day for day in observed if day is not None), default=None)


def _stock_trading_halt(
    db: Session, instrument: Instrument, requested: date | None
) -> dict[str, Any] | None:
    """The official stop of trading on the page's day (Issue #582).

    The day is the requested cutoff, or else the latest TAIEX session: the
    default cutoff is the stock's own last bar, which a stop leaves behind, so
    the header says why the price is older than the market.  A day the stock
    has a bar is a trading day whatever the stop says (TWSE's stated start can
    be a session early until a collect corrects it), so it has no stop.
    """

    day = requested or db.scalar(
        select(func.max(MarketBar.trading_date))
        .join(Instrument, Instrument.id == MarketBar.instrument_id)
        .where(
            Instrument.exchange == "TWSE",
            Instrument.instrument_type == "index",
            Instrument.symbol.in_({"TAIEX", "TWII"}),
        )
    )
    if day is None:
        return None
    row = halt_on(db, instrument.id, day)
    if row is None:
        return None
    traded = db.scalar(
        select(MarketBar.id)
        .where(
            MarketBar.instrument_id == instrument.id,
            MarketBar.trading_date == day,
        )
        .limit(1)
    )
    if traded is not None:
        return None
    return {**halt_dict(row), "as_of": day.isoformat()}


# Optional sections of the detail payloads (#601).  The stock page reads none
# of them, so GET /stocks/{exchange}/{symbol} builds one only when ``include``
# names it; /instruments/{symbol} keeps building all of its own.
STOCK_DETAIL_INCLUDES = frozenset(
    {"signals", "news", "features", "strategy_conditions", "corporate_actions"}
)
INSTRUMENT_DETAIL_INCLUDES = STOCK_DETAIL_INCLUDES - {"news"}
# Bars and chips rows: the stock page shows the newest 30 of each.
STOCK_DETAIL_ROWS = 30
INSTRUMENT_DETAIL_ROWS = 120


def _include_set(values: list[str], allowed: frozenset[str]) -> frozenset[str]:
    """``include=a&include=b`` or ``include=a,b``; an unknown name is a 422."""
    names = frozenset(
        part.strip() for value in values for part in value.split(",") if part.strip()
    )
    unknown = sorted(names - allowed)
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=f"unsupported include: {', '.join(unknown)}; "
            f"allowed: {', '.join(sorted(allowed))}",
        )
    return names


@router.get("/stocks/{exchange}/{symbol}")
def stock_detail(
    exchange: str,
    symbol: str,
    db: Session = Depends(get_db),
    as_of: date | None = None,
    include: IncludeQuery = None,
) -> dict[str, Any]:
    sections = _include_set(include or [], STOCK_DETAIL_INCLUDES)
    instrument_row = _find_instrument(db, symbol, exchange)
    if not instrument_row:
        raise HTTPException(status_code=404, detail="instrument not found")
    cutoff = _stock_cutoff(db, instrument_row, as_of)
    # No dated records means no shared cutoff can be established. Keep this
    # explicit; date.min prevents current feature/decision fallback from leaking in.
    decision_summary = (
        build_decision_summary(db, instrument_row, cutoff)
        if cutoff and cutoff >= date(1, 1, 8)
        else None
    )
    payload = _instrument_payload(
        db,
        instrument_row,
        cutoff or date.min,
        decision=decision_summary or {},
        include=sections,
        rows=STOCK_DETAIL_ROWS,
    )
    payload["decision_summary"] = decision_summary
    if payload["decision_summary"]:
        # The stock page's "加入追蹤" needs to know which strategy rows are tracked.
        strategies = payload["decision_summary"].get("strategies") or []
        tracked = open_plan_ids(db, [row["signal_id"] for row in strategies])
        for row in strategies:
            row["open_plan_id"] = tracked.get(row["signal_id"])
        payload["product_time"] = payload["decision_summary"].get("product_time")
        payload["response_generated_at"] = payload["decision_summary"].get(
            "response_generated_at"
        )
    payload["coverage"] = (
        payload["decision_summary"].get("coverage")
        if payload.get("decision_summary")
        else None
    )
    payload["trading_halt"] = _stock_trading_halt(db, instrument_row, as_of)
    # The page reads news_cutoff.as_of for its cutoff control; the news rows
    # themselves come from /news, so they are built only on include=news.
    payload["news_cutoff"] = {
        "as_of": cutoff.isoformat() if cutoff else None,
        "filter": "verified_publication_or_event",
        "limit": 20,
    }
    if "news" in sections:
        news_rows = db.scalars(
            select(NewsItem)
            .where(
                NewsItem.status == "active",
                or_(
                    NewsItem.time_consistency.is_(None),
                    NewsItem.time_consistency != "conflict",
                ),
                _news_symbol_filter(instrument_row),
                _stock_news_cutoff_filter(cutoff),
            )
            .outerjoin(Event, NewsItem.event_id == Event.id)
            .order_by(*_news_order_by())
            .limit(20)
        ).all()
        news_ai = news_ai_map(db, news_rows)
        relations = news_relations(db, news_rows)
        payload["news"] = [
            news_dict(db, item, news_ai, relations) for item in news_rows
        ]
    # The stock's row in the latest daily candidate list on or before the cutoff.
    payload["candidate"] = candidate_for_instrument(db, instrument_row.id, cutoff)
    # One row per registered strategy on the latest signal date (#274).
    payload["strategy_board"] = strategy_board(
        db, instrument_row, cutoff, payload["candidate"]
    )
    return payload


# 2～5 stocks side by side on one base date (#1670, docs/spec/compare.md):
# ``stocks=TWSE:2330,TPEx:6488`` given once (a repeated ``stocks`` is a 422: the shared
# cache key sorts the query, so repeated values would lose their order); ``as_of`` an
# earlier day, the latest TAIEX session on or before it is the base date.  Every stock
# is read together.
@router.get("/compare")
def compare(
    stocks: IncludeQuery = None,
    as_of: date | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    try:
        if stocks is not None and len(stocks) > 1:
            raise ValueError("give stocks once, comma-joined")
        keys = parse_stock_keys(stocks[0] if stocks else "")
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return build_comparison(db, keys, as_of)


@router.get("/candidates")
def candidates(
    date_: date | None = Query(default=None, alias="date"),
    limit: int = Query(CANDIDATES_DEFAULT_LIMIT, ge=1, le=CANDIDATES_MAX_LIMIT),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Stored daily candidates (candidate_score_v1); default is the latest list."""
    return candidate_list(db, date_, limit)


@router.get("/mainstream")
def mainstream(
    date_: date | None = Query(default=None, alias="date"),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Stored 主流族群前 20 (mainstream_v1, #768); default is the latest list."""
    return mainstream_list(db, date_)


@router.get("/h2")
def h2(
    date_: date | None = Query(default=None, alias="date"),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Stored H2 list (explore_research v2 X2, #881); default is the latest list."""
    return h2_list(db, date_)


@router.get("/strategy-lists/{strategy}")
def strategy_list(
    strategy: str,
    date_: date | None = Query(default=None, alias="date"),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Stored list of a registered strategy (app.strategy_lists, #1014); default is
    the latest list.  ``h2`` answers as ``/api/h2``; an unknown strategy is 404."""
    try:
        return read_list(db, strategy, date_)
    except UnknownStrategy:
        raise HTTPException(
            status_code=404, detail=f"unknown strategy: {strategy}"
        ) from None


@router.get("/candidate-pool")
def candidate_pool(
    date_: date | None = Query(default=None, alias="date"),
    include_rejected: bool = Query(default=False),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Stored candidate pool (#1020, #1222; the version a day was written in,
    ``meta.version``) of ``date`` (the latest evening when absent): the
    pre-open AI's input (#1041).

    ``meta.phases.morning`` is null until the morning run is stored; the
    evening never stands in for it.  Not a buy or sell signal
    (docs/spec/candidate_pool.md).
    """
    return stored_candidate_pool(db, date_, include_rejected=include_rejected)


@router.get("/theme-heat")
def theme_heat(
    date_: date | None = Query(default=None, alias="date"),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Stored theme heat (theme_heat_v1, #1017) of the latest day on or before ``date``.

    Not a buy or sell signal (docs/spec/theme_heat.md).
    """
    return stored_theme_heat(db, date_)


@router.get("/workbench/flow")
def workbench_flow(
    date_: date | None = Query(default=None, alias="date"),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """選股工作台的族群資金流與 5／10／20 日輪動 (#1709): both boards' groups on the
    last TAIEX session on or before ``date`` (the navbar's data date when absent).
    Shared: no holdings, plans or watchlist in it. Read from the daily's
    ``workbench_flows`` (``source=stored``), else computed (``source=computed``, not
    written, #1717). A description, not a buy or sell signal (docs/spec/workbench.md)."""
    if date_ is None:
        as_of = _dashboard_run(db)[3]
        date_ = date.fromisoformat(as_of) if as_of else None
    return group_flow_view(db, date_)


@router.get("/workbench/hot-stocks")
def workbench_hot_stocks(
    session_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """選股工作台的熱門股名單狀態 (#1710): both boards' hot groups' representatives
    with their statuses in the short and hold AI lists of ``session_date`` (the
    latest with an ended champion reading when absent). Shared: no holdings, plans or
    watchlist in it. The statuses are the AI lists' (inference), not a buy or sell
    signal (docs/spec/workbench.md)."""
    return hot_stocks_view(db, session_date)


@router.get("/workbench/mine")
def workbench_mine(
    session_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """選股工作台的「我的關注」 (#1710): held stocks, open tracking plans and the
    watchlist, each with its sources, industry and theme ids and its statuses in the
    two AI lists of ``session_date`` (as ``hot-stocks``). Personal: no-store."""
    return mine_view(db, session_date)


@router.get("/premarket-ai")
def premarket_ai(
    date_: date | None = Query(default=None, alias="date"),
    list_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """The pre-market AI reading (#1041/#1042, inference): the champion of the
    current prompt version of session ``date``, or of the latest session of
    ``list_date``, or the latest; ``status=missing`` without one.  Not a buy or
    sell signal (docs/spec/premarket_ai.md#顯示)."""
    return premarket_ai_view(db, date_, list_date)


@router.get("/ai-list")
def ai_list(
    date_: date | None = Query(default=None, alias="date"),
    kind: Literal["short", "hold"] = "hold",
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """The AI list (#1146, inference, not verified) of ``kind``: the short list
    (``ai_short_v1``) or the hold list (default; #1232): the champion of session
    ``date``, or the latest session of that list; a day without a done list
    shows the latest done one before it, with ``failure`` saying why (#1142 1/4
    Q1-5 A); ``status=missing`` without any.  With the user's 每筆風險額度 each
    pick with levels has its lots (#1508).  Not an order
    (docs/spec/ai_list.md#顯示)."""
    return ai_list_view(db, date_, kind=kind, per_trade_risk=read_per_trade_risk(db))


@router.get("/ai-list/trace")
def ai_list_trace(
    kind: Literal["short", "hold"] | None = None,
    before: date | None = None,
    days: int = Query(default=AI_LIST_TRACE_DAYS, ge=1, le=AI_LIST_TRACE_MAX_DAYS),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Each AI pick, one by one (#1671, docs/spec/ai_list_trace.md): the
    champion's done lists of the latest ``days`` session dates before
    ``before`` (``kind``, or both), each with its push (實際推送／補跑／未推送),
    model and prompt version, and each pick's reasons, levels, where it stands
    now (with the price date) and its scored result.  Read only; inference,
    not verified."""
    return ai_list_trace_view(db, kind=kind, before=before, days=days)


# 每筆風險額度 (#1508, docs/spec/ai_list.md 顯示): the one user setting so far, a
# positive whole number of yuan up to MAX_PER_TRADE_RISK, the only key the API
# writes (RiskSettingInput forbids any other).
PER_TRADE_RISK_KEY = "per_trade_risk"
MAX_PER_TRADE_RISK = 100_000_000


def _per_trade_risk_or_none(value: Any) -> int | None:
    if type(value) is int and 0 < value <= MAX_PER_TRADE_RISK:
        return value
    return None


def read_per_trade_risk(db: Session) -> int | None:
    """The stored 每筆風險額度, or None without one (a stored value out of range
    is none too: logged)."""

    row = db.get(UserSetting, PER_TRADE_RISK_KEY)
    if row is None:
        return None
    value = _per_trade_risk_or_none(row.value_json)
    if value is None:
        LOGGER.warning("user_settings per_trade_risk unreadable; treated as unset")
    return value


class RiskSettingInput(BaseModel):
    """``{"per_trade_risk": n}``: a whole number of yuan, 1 to MAX_PER_TRADE_RISK;
    no other key."""

    model_config = ConfigDict(extra="forbid")

    per_trade_risk: StrictInt = Field(gt=0, le=MAX_PER_TRADE_RISK)

    @field_validator("per_trade_risk", mode="before")
    @classmethod
    def json_safe_invalid_amount(cls, value: Any) -> Any:
        # NaN/Infinity in raw JSON fail StrictInt; a JSON-safe stand-in keeps the
        # 422 from echoing a nonfinite number (as PositionInput).
        if type(value) is float and not math.isfinite(value):
            return {"invalid_nonfinite_amount": str(value)}
        return value


@router.post("/settings/risk")
def save_risk_setting(
    setting: RiskSettingInput, db: Session = Depends(get_db)
) -> dict[str, Any]:
    """Store the 每筆風險額度 (#1508); ``/api/ai-list`` reads it back as ``sizing``."""

    row = db.get(UserSetting, PER_TRADE_RISK_KEY)
    if row is None:
        row = UserSetting(key=PER_TRADE_RISK_KEY)
        db.add(row)
    row.value_json = setting.per_trade_risk
    row.updated_at = utcnow()
    db.commit()
    return {PER_TRADE_RISK_KEY: setting.per_trade_risk}


@router.delete("/settings/risk")
def clear_risk_setting(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Clear the 每筆風險額度 (#1508); clearing none is fine too."""

    row = db.get(UserSetting, PER_TRADE_RISK_KEY)
    if row is not None:
        db.delete(row)
        db.commit()
    return {PER_TRADE_RISK_KEY: None}


def _news_symbol_filter(instrument: Instrument):
    """Match a JSON element of symbols_json, not a substring of another code.

    Official-event projections store the bare symbol; feed news stores
    ``exchange:symbol`` so a code listed on both exchanges stays distinct.
    """
    symbols = cast(NewsItem.symbols_json, String)
    return or_(
        symbols.contains(json.dumps(instrument.symbol), autoescape=True),
        symbols.contains(
            json.dumps(f"{instrument.exchange}:{instrument.symbol}"), autoescape=True
        ),
    )


def _stock_news_cutoff_filter(cutoff: date | None):
    """Apply original-time cutoff in SQL before the existing 20-row limit.

    app.news persists publication/event instants as UTC-naive DateTime. Date-only
    event roles stay dates; collection timestamps never qualify this section.
    """
    if cutoff is None:
        return False
    last_utc_instant = datetime.combine(cutoff, datetime.max.time()) - timedelta(
        hours=8
    )
    persisted = and_(
        NewsItem.display_time.is_not(None),
        NewsItem.time_basis.in_(_NEWS_TIME_BASIS_RANK),
        NewsItem.time_precision.in_(_NEWS_TIME_PRECISION_RANK),
    )
    event_day = func.coalesce(NewsItem.event_date, Event.event_date)
    original_fallback = or_(
        and_(
            NewsItem.published_at.is_not(None),
            NewsItem.published_at <= last_utc_instant,
        ),
        and_(
            NewsItem.published_at.is_(None),
            NewsItem.event_at.is_not(None),
            NewsItem.event_at <= last_utc_instant,
        ),
        and_(
            NewsItem.published_at.is_(None),
            NewsItem.event_at.is_(None),
            event_day <= cutoff,
        ),
    )
    return and_(
        NewsItem.time_consistency == "verified",
        or_(
            and_(
                persisted,
                NewsItem.time_basis.in_({"published", "event"}),
                NewsItem.time_precision == "datetime",
                NewsItem.display_time <= last_utc_instant,
            ),
            and_(
                persisted,
                NewsItem.time_basis == "event_date",
                NewsItem.time_precision == "date",
                event_day <= cutoff,
            ),
            and_(~func.coalesce(persisted, False), original_fallback),
        ),
    )


@router.get("/stocks/{exchange}/{symbol}/bars")
def stock_bars(
    exchange: str,
    symbol: str,
    interval: Literal["day", "week"] = "day",
    limit: int = Query(BARS_DEFAULT_LIMIT, ge=1, le=BARS_MAX_LIMIT),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    instrument = _find_instrument(db, symbol, exchange)
    if not instrument:
        raise HTTPException(status_code=404, detail="instrument not found")
    return build_stock_bars(db, instrument, interval=interval, limit=limit)


@router.get("/actions")
def actions(
    cursor: str | None = Query(default=None),
    limit: int = Query(default=25, ge=1, le=MAX_PAGE_SIZE),
    q: str | None = Query(default=None),
    view: Literal["focus", "with_observation", "all"] = DEFAULT_ACTION_VIEW,
    include_etf: bool = False,
    tier: int | None = Query(default=None, ge=0, le=len(ACTION_TIERS) - 1),
    state: str | None = None,
    held_only: bool = False,
    watchlist_only: bool = False,
    theme_id: str | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    run, as_of = latest_official_as_of(db)
    base, held_ids, unknown_ids, tier_source = action_list_rows(
        db,
        as_of,
        held_only=held_only,
        watchlist_only=watchlist_only,
        theme_id=theme_id,
    )
    needle = q.strip().casefold() if q and q.strip() else None
    # A search reaches every tier: the view and ETF filters are for browsing.
    listed = [
        row
        for row in base
        if (
            needle in f"{row.symbol} {row.name}".casefold()
            if needle
            else action_view_hidden_reason(row, view, include_etf) is None
        )
    ]
    offset = _decode_cursor(cursor)
    carried = _action_cursor_holdings(cursor)
    built: dict[int, dict[str, Any]] = {}
    if state:
        # A state filter depends on the composed decision and therefore cannot
        # be answered from the cheap projection.  It is a research query kept
        # for compatibility (it builds every searched row); the daily page
        # does not send it.  It ignores ``view``, ``include_etf`` and ``tier``,
        # and ``summary`` (tiers, hidden, views) still counts the projection,
        # not the rows of this state (#301 review L2).
        searched = listed if needle else list(base)
        built = order_holdings(db, as_of, searched)
        rows_by_id = {row.instrument_id: row for row in searched}
        summaries = summaries_in_order(
            db, as_of, [row.instrument_id for row in searched], built
        )
        matched = [item for item in summaries if item.get("action_state") == state]
        selected = [rows_by_id[item["instrument"]["id"]] for item in matched]
        built = {item["instrument"]["id"]: item for item in matched}
    else:
        selected = [row for row in listed if tier is None or row.tier == tier]
        holdings = [row for row in selected if row.tier == 0]
        if carried is not None and sorted(carried) != sorted(
            row.instrument_id for row in holdings
        ):
            carried = None
        # Tier 0 is ordered by its summaries.  The first page that reaches it
        # builds every holding once (at most the holdings plus the limit) and
        # passes the order on in its cursor, so a later page builds only its
        # own rows (#278 統籌 6420102565).
        if any(row.tier == 0 for row in selected[offset : offset + limit]):
            if carried is None:
                built = order_holdings(db, as_of, selected)
                carried = [row.instrument_id for row in selected if row.tier == 0]
            else:
                order = {item_id: index for index, item_id in enumerate(carried)}
                selected = (
                    sorted(holdings, key=lambda row: order[row.instrument_id])
                    + selected[len(holdings) :]
                )
    page_rows = selected[offset : offset + limit]
    page = summaries_in_order(
        db, as_of, [row.instrument_id for row in page_rows], built
    )
    tier_of = {row.instrument_id: row for row in page_rows}
    # Conditional stocks the day's candidate run left out for the liquidity
    # floor (candidate_score_v6, #490): their row says so next to 成立.
    floor_exclusions = (
        liquidity_exclusions(read_candidate_run(db, as_of)) if as_of else {}
    )
    items = []
    for item in page:
        row = tier_of[item["instrument"]["id"]]
        items.append(
            compact_action_summary(item)
            | {
                "tier": row.tier,
                "candidate": {
                    "rank": row.candidate_rank,
                    "total_score": row.candidate_score,
                }
                if row.candidate_rank is not None
                else None,
                # Tiers 3 and 4: conditions and price gap only, no level
                # (#277-B); null without a strategy_levels row.
                "nearness": row.nearness if row.tier in (3, 4) else None,
                "liquidity": floor_exclusions.get(row.instrument_id)
                if row.candidate_rank is None
                else None,
            }
        )
    total = len(selected)
    response = _cursor_response(
        items,
        offset=offset,
        limit=limit,
        total=total,
        data_as_of=run.data_as_of if run else (as_of.isoformat() if as_of else None),
        sort=ACTION_TIER_SORT,
    )
    if response["meta"]["next_cursor"] and carried is not None and not state:
        response["meta"]["next_cursor"] = _encode_action_cursor(
            offset + len(items), carried
        )
    return response | {
        "taxonomy": ACTION_LABELS,
        "summary": {
            "total": total,
            "held": sum(row.instrument_id in held_ids for row in base),
            "held_unknown": sum(row.instrument_id in unknown_ids for row in base),
            "scope": "filtered_results",
            # Stored daily tiers or a live computation, and why (#476).
            "tier_source": tier_source,
        }
        | action_tier_summary(base, listed, view, include_etf),
    }


@router.get("/actions/{exchange}/{symbol}")
def action_detail(
    exchange: str, symbol: str, db: Session = Depends(get_db)
) -> dict[str, Any]:
    instrument = _find_instrument(db, symbol, exchange)
    if not instrument:
        raise HTTPException(status_code=404, detail="instrument not found")
    decision = build_decision_summary(db, instrument)
    return {
        "decision_summary": decision,
        "product_time": decision.get("product_time"),
        "response_generated_at": decision.get("response_generated_at"),
    }


@router.get("/system/perf")
def system_perf(
    days: int = Query(default=14, ge=1, le=perf_trend.ROLLUP_KEEP_DAYS),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """The performance trend (#1668, docs/ops/PERF_TIMING.md 效能趨勢): reads perf_rollups and the
    pre-deploy check's result files only; never writes."""
    today = utcnow().replace(tzinfo=timezone.utc).astimezone(perf_timing.TAIPEI).date()
    return perf_trend.trend_view(db, perf_timing.perf_log_dir(), today, days)


@router.get("/system/data-quality")
def system_data_quality(
    cursor: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=MAX_PAGE_SIZE),
    q: str | None = Query(default=None),
    entity_type: str | None = None,
    status: str | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    query = select(DataQuality)
    if entity_type:
        query = query.where(DataQuality.entity_type == entity_type)
    if status:
        query = query.where(DataQuality.status == status)
    rows = db.scalars(
        query.order_by(desc(DataQuality.as_of_date), desc(DataQuality.id))
    ).all()
    needle = q.strip().casefold() if q and q.strip() else None
    if needle:
        rows = [
            row
            for row in rows
            if needle
            in f"{row.entity_type} {row.entity_key} {row.status} {row.source or ''}".casefold()
        ]
    offset = _decode_cursor(cursor)
    page = rows[offset : offset + limit]
    return _cursor_response(
        [quality_dict(item) for item in page],
        offset=offset,
        limit=limit,
        total=len(rows),
        data_as_of=None,
        sort="as_of_date desc, id desc",
    )


@router.get("/glossary")
def glossary(
    q: str | None = Query(default=None), category: str | None = None
) -> dict[str, Any]:
    items = glossary_terms(q=q, category=category)
    return {"items": items, "meta": {"version": GLOSSARY_VERSION, "total": len(items)}}


@router.get("/groups")
def groups(
    q: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    limit: int | None = Query(
        default=None, ge=1, le=MAX_PAGE_SIZE, include_in_schema=False
    ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    page_size = _effective_page_size(page_size, limit)
    scores = latest_scores(db)
    rows = [
        score_dict(group, scores.get(group.id), db)
        for group in db.scalars(
            select(ThemeGroup).where(ThemeGroup.active.is_(True))
        ).all()
    ]
    if q and q.strip():
        needle = q.strip().casefold()
        rows = [
            row
            for row in rows
            if any(
                needle in str(row.get(field) or "").casefold()
                for field in ("group_id", "name", "group_type", "leaderboard")
            )
        ]
    rows = sorted(
        rows, key=lambda item: (item["rank"] is None, item["rank"] or 999, item["name"])
    )
    total = len(rows)
    start = (page - 1) * page_size
    return _page_response(
        rows[start : start + page_size], page=page, page_size=page_size, total=total
    )


@router.get("/groups/{group_id}")
def group_detail(group_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    group = db.get(ThemeGroup, group_id)
    if not group:
        raise HTTPException(status_code=404, detail="group not found")
    score = latest_scores(db).get(group_id)
    memberships = db.scalars(
        select(GroupMembership)
        .where(GroupMembership.group_id == group_id)
        .order_by(GroupMembership.valid_from, GroupMembership.id)
    ).all()
    members: list[dict[str, Any]] = []
    for membership in memberships:
        instrument = db.get(Instrument, membership.instrument_id)
        if not instrument:
            continue
        latest_bar = db.scalar(
            select(MarketBar)
            .where(MarketBar.instrument_id == instrument.id)
            .order_by(desc(MarketBar.trading_date))
            .limit(1)
        )
        latest_feature = db.scalar(
            select(TechnicalFeature)
            .where(TechnicalFeature.instrument_id == instrument.id)
            .order_by(desc(TechnicalFeature.trading_date))
            .limit(1)
        )
        members.append(
            {
                **(instrument_dict(instrument) or {}),
                "role": membership.role,
                "confidence": membership.confidence,
                "valid_from": as_date(membership.valid_from),
                "valid_to": as_date(membership.valid_to),
                "latest_bar": bar_dict(latest_bar),
                "features": latest_feature.features_json if latest_feature else {},
            }
        )
    members.sort(
        key=lambda item: (
            item["latest_bar"] is None,
            -(item["latest_bar"]["close"] if item["latest_bar"] else 0),
        )
    )
    return {
        "group": score_dict(group, score, db),
        "members": members,
        "methodology": _score_details(score).get("methodology", {}),
    }


@router.get("/instruments")
def instruments(
    q: SearchQuery = None,
    instrument_type: str | None = None,
    exchange: str | None = None,
    watchlist_only: bool = False,
    securities_only: bool = False,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    limit: int | None = Query(
        default=None, ge=1, le=MAX_PAGE_SIZE, include_in_schema=False
    ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    # Also the navbar search suggestions (Issue 599): securities_only drops the index and
    # futures rows that have no stock page, and a query ranks the exact symbol first.
    page_size = _effective_page_size(page_size, limit)
    query = select(Instrument).where(Instrument.status == "active")
    if securities_only:
        query = query.where(Instrument.instrument_type.not_in(NON_SECURITY_TYPES))
    order_by: tuple[Any, ...] = (Instrument.exchange, Instrument.symbol, Instrument.id)
    term = _search_term(q)
    if term:
        query = query.where(_contains_text(term, Instrument.symbol, Instrument.name))
        symbol = func.upper(Instrument.symbol)
        upper = term.upper()
        rank = case(
            (symbol == upper, 0),
            (symbol.startswith(upper, autoescape=True), 1),
            (Instrument.name == term, 2),
            (Instrument.name.startswith(term, autoescape=True), 3),
            else_=4,
        )
        order_by = (rank, *order_by)
    if instrument_type:
        query = query.where(Instrument.instrument_type == instrument_type)
    if exchange:
        query = query.where(Instrument.exchange == exchange)
    if watchlist_only:
        query = query.where(Instrument.is_watchlisted.is_(True))
    rows, total = _paginate_query(
        db,
        query,
        page=page,
        page_size=page_size,
        order_by=order_by,
    )
    return _page_response(
        [instrument_dict(item) for item in rows],
        page=page,
        page_size=page_size,
        total=total,
    )


def _find_instrument(
    db: Session, symbol: str, exchange: str | None = None
) -> Instrument | None:
    query = select(Instrument).where(Instrument.symbol == symbol)
    if exchange:
        query = query.where(Instrument.exchange == exchange)
    return db.scalar(query.order_by(Instrument.id).limit(1))


def _instrument_quality_summary(
    db: Session,
    instrument: Instrument,
    bars: list[MarketBar],
    decision: dict[str, Any],
) -> dict[str, Any]:
    run, as_of = latest_official_as_of(db)
    latest_bar = bars[0] if bars else None
    market_missing: list[str] = []
    if not run or run.status != "success" or not as_of:
        market_missing.append("official_run")
    if not latest_bar:
        market_missing.append("market_bar")
    elif as_of and latest_bar.trading_date != as_of:
        market_missing.append("latest_market_date")
    elif "fixture" in (latest_bar.source or "").casefold():
        market_missing.append("official_market_source")
    market_status = (
        "complete" if not market_missing else ("partial" if latest_bar else "missing")
    )
    research_status = decision.get("data_quality") or "missing"
    if research_status == "complete":
        research_label = "策略判斷資料完整"
    else:
        # Product pages must not expose the raw/ambiguous distinction between
        # partial and insufficient.  The missing_fields list below carries the
        # exact reason; this label only states the research purpose.
        research_label = "策略判斷資料不足"
    return {
        "market": {
            "status": market_status,
            "label": "當日行情來源完整"
            if market_status == "complete"
            else "當日行情來源尚未完整",
            "as_of": as_of.isoformat() if as_of else None,
            "missing_fields": market_missing,
            "source": run.source if run else None,
        },
        "research": {
            "status": research_status,
            "label": research_label,
            "as_of": decision.get("as_of"),
            "missing_fields": decision.get("blocking_reasons") or [],
            "action_state": decision.get("action_state"),
        },
        "instrument": f"{instrument.exchange}:{instrument.symbol}",
    }


def _source_action_classification(
    item: CorporateAction, instrument: Instrument
) -> dict[str, Any]:
    """Project local source-field consistency, not event identity or authenticity."""
    details = item.details_json
    raw = details.get("Exdividend") if isinstance(details, Mapping) else None
    result = {
        "kind": "unknown",
        "label": "未知",
        "raw": {"field": "Exdividend", "value": raw if isinstance(raw, str) else None},
        "reason": "unsupported_source",
    }
    if item.source != "twse" or instrument.exchange != "TWSE":
        return result
    if not isinstance(details, Mapping) or not details:
        return dict(result, reason="invalid_details")
    fields = [details.get(key) for key in ("Code", "Date", "Exdividend")]
    if any(not isinstance(value, str) or not value.strip() for value in fields):
        return dict(result, reason="missing_official_field")
    code, day, kind = (value.strip() for value in fields)

    def roc_date(value: str) -> date | None:
        if len(value) != 7 or not value.isascii() or not value.isdigit():
            return None
        try:
            return date(int(value[:3]) + 1911, int(value[3:5]), int(value[5:]))
        except ValueError:
            return None

    parsed_day = roc_date(day)
    kinds = {
        "息": ("ex_dividend", "除息"),
        "權": ("ex_right", "除權"),
        "權息": ("ex_right_and_dividend", "除權息"),
    }
    for alias in ("股票代號", "證券代號", "除權息日期", "除權息"):
        value = details.get(alias)
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        if not isinstance(value, str):
            return dict(result, reason="alias_conflict")
        value = value.strip()
        if alias == "除權息日期":
            matches = parsed_day is not None and roc_date(value) == parsed_day
        elif alias == "除權息":
            matches = value in kinds and value == kind
        else:
            matches = value == code
        if not matches:
            return dict(result, reason="alias_conflict")
    if (
        code != instrument.symbol
        or parsed_day is None
        or parsed_day != item.action_date
    ):
        return dict(result, reason="identity_mismatch")
    if kind not in kinds:
        return dict(result, reason="unknown_raw_value")
    return dict(
        result,
        kind=kinds[kind][0],
        label=kinds[kind][1],
        reason="trusted_twse_exact_fields",
    )


def _revenue_correction(item: MonthlyRevenue) -> dict[str, Any]:
    """A month's 已更正 and the snapshot values the MOPS ones replaced (#543)."""

    kept = (item.data_json or {}).get(SUPERSEDED_KEY)
    if not isinstance(kept, dict):
        return {"corrected": False, "superseded_snapshot": None}
    return {
        "corrected": True,
        "superseded_snapshot": {
            key: kept.get(key)
            for key in (
                "revenue",
                "prior_year_revenue",
                "yoy",
                "cumulative_revenue",
                "source",
                "release_date",
            )
        },
    }


@router.get("/instruments/{symbol}")
def instrument_detail(
    symbol: str,
    exchange: str | None = None,
    db: Session = Depends(get_db),
    as_of: date | None = None,
) -> dict[str, Any]:
    instrument = _find_instrument(db, symbol, exchange)
    if not instrument:
        raise HTTPException(status_code=404, detail="instrument not found")
    decision = (
        build_decision_summary(db, instrument, as_of)
        if as_of is None or as_of >= date(1, 1, 8)
        else {}
    )
    return _instrument_payload(
        db,
        instrument,
        as_of,
        decision=decision,
        include=INSTRUMENT_DETAIL_INCLUDES,
        rows=INSTRUMENT_DETAIL_ROWS,
    )


def _instrument_payload(
    db: Session,
    instrument: Instrument,
    as_of: date | None,
    *,
    decision: dict[str, Any],
    include: frozenset[str],
    rows: int,
) -> dict[str, Any]:
    """The detail payload shared by /instruments/{symbol} and the stock page.

    ``include`` names the optional sections to build; a section that is not
    requested is neither queried nor returned (#601).  ``rows`` caps bars and
    chips.  ``decision`` is the caller's decision summary for ``as_of``.
    """
    bars = db.scalars(
        select(MarketBar)
        .where(
            MarketBar.instrument_id == instrument.id,
            MarketBar.trading_date <= (as_of or date.max),
        )
        .order_by(desc(MarketBar.trading_date), desc(MarketBar.id))
        .limit(rows)
    ).all()
    feature = (
        db.scalar(
            select(TechnicalFeature)
            .where(
                TechnicalFeature.instrument_id == instrument.id,
                TechnicalFeature.trading_date <= (as_of or date.max),
            )
            .order_by(desc(TechnicalFeature.trading_date), desc(TechnicalFeature.id))
            .limit(1)
        )
        if "features" in include
        else None
    )
    memberships = db.scalars(
        select(GroupMembership)
        .join(ThemeGroup, ThemeGroup.id == GroupMembership.group_id)
        .where(
            GroupMembership.instrument_id == instrument.id,
            # Theme candidates are unverified AI proposals awaiting review
            # (#1018): never a group of the stock on its page.
            ThemeGroup.group_type != THEME_CANDIDATE_GROUP_TYPE,
            GroupMembership.valid_from <= (as_of or date.max),
            or_(GroupMembership.valid_to.is_(None), GroupMembership.valid_to >= as_of)
            if as_of
            else True,
        )
        .order_by(GroupMembership.valid_from)
    ).all()
    chips = db.scalars(
        select(ChipSnapshot)
        .where(
            ChipSnapshot.instrument_id == instrument.id,
            ChipSnapshot.trading_date <= (as_of or date.max),
        )
        .order_by(desc(ChipSnapshot.trading_date), desc(ChipSnapshot.id))
        .limit(rows)
    ).all()
    fundamentals = db.scalars(
        select(FundamentalSnapshot)
        .where(
            FundamentalSnapshot.instrument_id == instrument.id,
            FundamentalSnapshot.period_end <= (as_of or date.max),
            FundamentalSnapshot.announcement_date <= as_of if as_of else True,
        )
        .order_by(desc(FundamentalSnapshot.period_end))
        .limit(20)
    ).all()
    # The stock page's 月營收 table (#530): the 12 newest months available by
    # the cutoff (可得日 = announcement_date; available at the end of that day).
    monthly_revenues = db.scalars(
        select(MonthlyRevenue)
        .where(
            MonthlyRevenue.instrument_id == instrument.id,
            MonthlyRevenue.revenue_month <= (as_of or date.max),
            MonthlyRevenue.announcement_date <= as_of if as_of else True,
        )
        .order_by(desc(MonthlyRevenue.revenue_month))
        .limit(12)
    ).all()
    events = db.scalars(
        select(Event)
        .where(
            Event.instrument_id == instrument.id,
            Event.event_date <= (as_of or date.max),
        )
        .order_by(desc(Event.event_date), desc(Event.id))
        .limit(50)
    ).all()
    quality = db.scalars(
        select(DataQuality)
        .where(
            DataQuality.entity_type == "instrument",
            DataQuality.entity_key == f"{instrument.exchange}:{instrument.symbol}",
            DataQuality.as_of_date <= (as_of or date.max),
        )
        .order_by(desc(DataQuality.as_of_date), desc(DataQuality.id))
        .limit(10)
    ).all()
    payload: dict[str, Any] = {
        "instrument": instrument_dict(instrument),
        "bars": [bar_dict(item) for item in reversed(bars)],
        "groups": [
            _stock_group_row(db, membership, instrument, as_of)
            for membership in memberships
        ],
        "chips": [chip_dict(item) for item in reversed(chips)],
        "fundamentals": [
            {
                "period_end": as_date(item.period_end),
                "fiscal_period": item.fiscal_period,
                "announcement_date": as_date(item.announcement_date),
                "revenue": item.revenue,
                "eps": item.eps,
                "roe": item.roe,
                "source": item.source,
                "data_as_of": item.data_as_of,
            }
            for item in fundamentals
        ],
        "monthly_revenues": [
            {
                "revenue_month": item.revenue_month.strftime("%Y-%m"),
                "revenue": item.revenue,
                "prior_year_revenue": item.prior_year_revenue,
                "yoy": item.yoy,
                "cumulative_revenue": item.cumulative_revenue,
                "announcement_date": as_date(item.announcement_date),
                "announcement_basis": (item.data_json or {}).get("announcement_basis"),
                "source": item.source,
                "data_as_of": item.data_as_of,
                **_revenue_correction(item),
            }
            for item in monthly_revenues
        ],
        "events": [
            {
                "date": as_date(item.event_date),
                "type": item.event_type,
                "title": item.title,
                "description": item.description,
                "source": item.source,
                "data_as_of": item.data_as_of,
            }
            for item in events
        ],
        "data_quality": [quality_dict(item) for item in quality],
        "product_time": decision.get("product_time"),
        "response_generated_at": decision.get("response_generated_at"),
        "quality_summary": _instrument_quality_summary(db, instrument, bars, decision),
    }
    if "features" in include:
        payload["features"] = (
            feature.features_json
            if feature and feature.features_json is not None
            else {}
        )
        payload["feature_snapshot"] = (
            {
                "trading_date": as_date(feature.trading_date),
                "source": feature.source,
                "created_at": as_utc_datetime(feature.created_at),
            }
            if feature
            else None
        )
    if "corporate_actions" in include:
        actions = db.scalars(
            select(CorporateAction)
            .where(
                CorporateAction.instrument_id == instrument.id,
                CorporateAction.action_date <= (as_of or date.max),
            )
            .order_by(desc(CorporateAction.action_date))
            .limit(50)
        ).all()
        payload["corporate_actions"] = [
            {
                "date": as_date(item.action_date),
                "type": item.action_type,
                "source_action_classification": _source_action_classification(
                    item, instrument
                ),
                "cash_dividend": item.cash_dividend,
                "stock_dividend_ratio": item.stock_dividend_ratio,
                "split_ratio": item.split_ratio,
                "reference_price": item.reference_price,
                "source": item.source,
                "data_as_of": item.data_as_of,
            }
            for item in actions
        ]
    if "strategy_conditions" in include:
        payload["strategy_conditions"] = {
            strategy.kind: {
                "label": strategy.label_zh,
                "requires": list(strategy.requires_zh),
                "source": "系統固定研究規則",
                "technical": {
                    "rule_label": f"{strategy.label_zh}固定版本",
                    "basis_label": "只使用資料日以前的已驗證資料",
                },
            }
            for strategy in REGISTRY.values()
        }
    if "signals" in include:
        signals = db.scalars(
            select(Signal)
            .where(
                Signal.instrument_id == instrument.id,
                product_signal(),
                Signal.signal_date <= (as_of or date.max),
            )
            .order_by(desc(Signal.signal_date), desc(Signal.id))
            .limit(20)
        ).all()
        payload["signals"] = [signal_dict(db, item) for item in signals]
    return payload


@router.get("/signals")
def signals(
    status: str | None = None,
    instrument_symbol: str | None = None,
    q: SearchQuery = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    limit: int | None = Query(
        default=None, ge=1, le=MAX_PAGE_SIZE, include_in_schema=False
    ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    page_size = _effective_page_size(page_size, limit)
    query = (
        select(Signal)
        .join(Instrument, Instrument.id == Signal.instrument_id)
        .where(product_signal())
    )
    if status:
        query = query.where(Signal.status == status)
    if instrument_symbol:
        query = query.where(Instrument.symbol == instrument_symbol)
    term = _search_term(q)
    if term:
        query = query.where(
            _contains_text(term, Signal.signal_key, Instrument.symbol, Instrument.name)
        )
    rows, total = _paginate_query(
        db,
        query,
        page=page,
        page_size=page_size,
        order_by=(desc(Signal.signal_date), desc(Signal.id)),
    )
    return _page_response(
        [signal_dict(db, item) for item in rows],
        page=page,
        page_size=page_size,
        total=total,
    )


@router.get("/signals/{signal_id}")
def signal_detail(signal_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    signal = db.get(Signal, signal_id)
    if not signal:
        raise HTTPException(status_code=404, detail="signal not found")
    evaluations = db.scalars(
        select(SignalEvaluation)
        .where(SignalEvaluation.signal_id == signal.id)
        .order_by(SignalEvaluation.session_no, SignalEvaluation.session_date)
    ).all()
    settlements = db.scalars(
        select(SignalSettlement)
        .where(SignalSettlement.signal_id == signal.id)
        .order_by(SignalSettlement.horizon)
    ).all()
    return {
        "signal": signal_dict(db, signal),
        "evaluations": [evaluation_dict(item) for item in evaluations],
        "settlements": [settlement_dict(item) for item in settlements],
    }


@router.get("/events")
def events(
    q: str | None = Query(default=None),
    event_type: str | None = None,
    exchange: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    limit: int | None = Query(
        default=None, ge=1, le=MAX_PAGE_SIZE, include_in_schema=False
    ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    page_size = _effective_page_size(page_size, limit)
    query = select(Event).outerjoin(Instrument, Instrument.id == Event.instrument_id)
    if event_type:
        query = query.where(Event.event_type == event_type)
    if exchange:
        query = query.where(Instrument.exchange == exchange)
    if q and q.strip():
        needle = f"%{q.strip()}%"
        query = query.where(
            or_(
                Event.title.ilike(needle),
                Event.description.ilike(needle),
                Event.event_type.ilike(needle),
                Event.source.ilike(needle),
                Instrument.symbol.ilike(needle),
                Instrument.name.ilike(needle),
            )
        )
    rows, total = _paginate_query(
        db,
        query,
        page=page,
        page_size=page_size,
        order_by=(desc(Event.event_date), desc(Event.id)),
    )
    return _page_response(
        [event_dict(db, item) for item in rows],
        page=page,
        page_size=page_size,
        total=total,
    )


def _tracking_rows(db: Session, signal_key: str | None = None) -> list[dict[str, Any]]:
    # The signal is chosen in SQL before the limit: a backtest run writes tens
    # of thousands of newer evaluations, which would otherwise fill the 1,000
    # rows and leave a product signal's tracking empty (#484).
    query = (
        select(SignalEvaluation, Signal)
        .join(Signal, Signal.id == SignalEvaluation.signal_id)
        .where(
            Signal.signal_key == signal_key
            if signal_key is not None
            else product_signal()
        )
        .order_by(desc(SignalEvaluation.session_date), desc(SignalEvaluation.id))
        .limit(1000)
    )
    rows: list[dict[str, Any]] = []
    for evaluation, signal in db.execute(query).all():
        instrument = db.get(Instrument, signal.instrument_id)
        rows.append(
            {
                "signal": signal_dict(db, signal),
                "instrument": instrument_dict(instrument),
                "evaluation": evaluation_dict(evaluation),
            }
        )
    return rows


class PlanInput(BaseModel):
    """A rule signal (``signal_id``, optionally its candidate) or an AI list pick
    (``ai_list_pick_id``, #1148): exactly one of the two."""

    signal_id: StrictInt | None = None
    daily_candidate_id: StrictInt | None = None
    ai_list_pick_id: StrictInt | None = None

    @model_validator(mode="after")
    def _one_source(self) -> "PlanInput":
        if (self.signal_id is None) == (self.ai_list_pick_id is None):
            raise ValueError("give signal_id or ai_list_pick_id, not both")
        if self.ai_list_pick_id is not None and self.daily_candidate_id is not None:
            raise ValueError("daily_candidate_id goes with signal_id only")
        return self


def _plan_error(error: PlanRequestError) -> HTTPException:
    return HTTPException(status_code=error.status_code, detail=error.code)


@router.get("/tracking")
def tracking(
    status: PlanScope = "all",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """User tracking plans (docs/spec/tracking.md 使用者追蹤計畫): open first, then the latest ended.

    The system signal tracking of one signal stays at /tracking/{signal_key}.
    """
    query, order_by = plan_list_query(status)
    rows, total = _paginate_query(
        db, query, page=page, page_size=page_size, order_by=order_by
    )
    return {
        **_page_response(
            [plan_dict(db, plan) for plan in rows],
            page=page,
            page_size=page_size,
            total=total,
        ),
        "summary": plan_summary(db),
        "meta": tracking_meta(),
    }


@router.post("/tracking")
def add_tracking_plan(
    plan_input: PlanInput, db: Session = Depends(get_db)
) -> dict[str, Any]:
    """Track a conditional signal of the stock's latest data date, or an AI list
    pick's checked levels (idempotent)."""
    try:
        if plan_input.ai_list_pick_id is not None:
            plan, created = create_plan_from_pick(db, plan_input.ai_list_pick_id)
        else:
            plan, created = create_plan(
                db,
                plan_input.signal_id,
                daily_candidate_id=plan_input.daily_candidate_id,
            )
    except PlanRequestError as error:
        db.rollback()
        raise _plan_error(error) from error
    db.commit()
    return {"created": created, "plan": plan_dict(db, plan), "meta": tracking_meta()}


@router.get("/tracking/plans/{plan_id}")
def tracking_plan(plan_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    plan = db.get(TrackingPlan, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="plan_not_found")
    return {
        "plan": plan_dict(db, plan),
        "sessions": plan_sessions(db, plan),
        "meta": tracking_meta(),
    }


@router.post("/tracking/plans/{plan_id}/cancel")
def cancel_tracking_plan(plan_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Cancel an open plan (idempotent); the plan and its sessions are kept."""
    try:
        plan = cancel_plan(db, plan_id)
    except PlanRequestError as error:
        db.rollback()
        raise _plan_error(error) from error
    db.commit()
    return {"plan": plan_dict(db, plan), "meta": tracking_meta()}


@router.get("/tracking/{signal_key}")
def tracking_signal(signal_key: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    signal = db.scalar(select(Signal).where(Signal.signal_key == signal_key))
    if not signal:
        raise HTTPException(status_code=404, detail="signal not found")
    settlements = db.scalars(
        select(SignalSettlement)
        .where(SignalSettlement.signal_id == signal.id)
        .order_by(SignalSettlement.horizon)
    ).all()
    return {
        "signal": signal_dict(db, signal),
        "evaluations": _tracking_rows(db, signal_key),
        "settlements": [settlement_dict(item) for item in settlements],
    }


class PositionInput(BaseModel):
    symbol: str
    exchange: str | None = None
    shares: StrictInt | StrictStr | None = None
    unit: str | None = None
    quantity: StrictInt | StrictStr | None = None
    quantity_lots: StrictInt | StrictStr | None = None
    odd_lot_shares: StrictInt | StrictStr | None = None
    average_cost: float | None = Field(default=None, ge=0)
    stop_price: float | None = Field(default=None, ge=0)
    risk_budget: float | None = Field(default=None, ge=0)
    note: str | None = None

    @field_validator("average_cost", "stop_price", "risk_budget", mode="before")
    @classmethod
    def validate_portfolio_value(cls, value: Any) -> Any:
        if value is None:
            return None
        if type(value) in {int, float}:
            try:
                number = float(value)
            except OverflowError:
                number = math.inf
            if math.isfinite(number) and number >= 0:
                return number
        # Invalid raw JSON may contain NaN/Infinity, even inside containers.
        # A safe replacement fails the float field without echoing those
        # values into a 422 response or reaching any database mutation.
        return {
            "invalid_portfolio_value": "expected a finite nonnegative JSON number or null"
        }

    @field_validator(
        "shares", "quantity", "quantity_lots", "odd_lot_shares", mode="before"
    )
    @classmethod
    def json_safe_invalid_quantity(cls, value: Any) -> Any:
        # JSON decoders may admit NaN/Infinity. An invalid JSON-safe object
        # fails both strict branches, so 422 cannot echo a nonfinite number.
        if type(value) is float and not math.isfinite(value):
            return {"invalid_nonfinite_quantity": str(value)}
        return value

    @field_validator(
        "shares", "quantity", "quantity_lots", "odd_lot_shares", mode="after"
    )
    @classmethod
    def validate_quantity_value(cls, value: Any) -> Any:
        # Reject malformed quantities before model-level representation checks.
        if value is not None:
            shares_from_position_quantity(shares=value)
        return value

    @model_validator(mode="after")
    def normalize_quantity(self) -> "PositionInput":
        self.shares = shares_from_position_quantity(
            shares=self.shares,
            unit=self.unit,
            quantity=self.quantity,
            quantity_lots=self.quantity_lots,
            odd_lot_shares=self.odd_lot_shares,
        )
        return self


def position_dict(db: Session, position: PortfolioPosition) -> dict[str, Any]:
    instrument = db.get(Instrument, position.instrument_id)
    quote, latest_bar = portfolio_quote(db, position.instrument_id)
    total = trusted_position_shares(position.shares, position.shares_integer)
    quantity = share_quantity_dict(total) if total is not None else None
    # Numeric compatibility never exposes an unsafe or conflicting raw Float.
    shares = total if total is not None and total <= MAX_SAFE_SHARES else None
    values = {
        field: read_portfolio_value(getattr(position, field))
        for field in ("average_cost", "stop_price", "risk_budget")
    }
    average_cost = values["average_cost"][0]
    market_value = unrealized_pnl = None
    if total is None:
        market_status = pnl_status = "quantity_unknown"
    elif total > MAX_SAFE_SHARES:
        market_status = pnl_status = "precision_unsupported"
    else:
        price = quote["close"]
        market_status = quote["close_status"]
        if market_status == "known":
            try:
                market_value = price * shares
                market_status = (
                    "local_estimate" if math.isfinite(market_value) else "invalid"
                )
            except (OverflowError, TypeError, ValueError):
                market_status = "invalid"
            if market_status != "local_estimate":
                market_value = None
        cost_status = values["average_cost"][1]
        pnl_status = (
            "invalid"
            if cost_status == "invalid"
            else "missing"
            if cost_status == "missing"
            else market_status
        )
        if market_status == "local_estimate" and cost_status == "known":
            unrealized_pnl = market_value - average_cost * shares
            pnl_status = (
                "local_estimate" if math.isfinite(unrealized_pnl) else "invalid"
            )
            if pnl_status != "local_estimate":
                unrealized_pnl = None
    return {
        "id": position.id,
        "instrument": instrument_dict(instrument),
        "shares": shares,
        "shares_exact": quantity["total_shares_exact"] if quantity else None,
        "quantity": quantity,
        "position_quantity_status": "known" if total is not None else "unknown",
        **{field: value for field, (value, _status) in values.items()},
        "portfolio_value_status": {
            field: status for field, (_value, status) in values.items()
        },
        "note": position.note,
        "updated_at": as_utc_datetime(position.updated_at),
        "latest_bar": latest_bar,
        "portfolio_quote": quote,
        "market_value": market_value,
        "unrealized_pnl": unrealized_pnl,
        "valuation_status": {
            "market_value": market_status,
            "unrealized_pnl": pnl_status,
        },
    }


@router.get("/portfolio")
def portfolio(
    q: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    limit: int | None = Query(
        default=None, ge=1, le=MAX_PAGE_SIZE, include_in_schema=False
    ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    page_size = _effective_page_size(page_size, limit)
    query = select(PortfolioPosition).join(
        Instrument, Instrument.id == PortfolioPosition.instrument_id
    )
    if q and q.strip():
        needle = f"%{q.strip()}%"
        query = query.where(
            or_(Instrument.symbol.ilike(needle), Instrument.name.ilike(needle))
        )
    rows, total = _paginate_query(
        db,
        query,
        page=page,
        page_size=page_size,
        order_by=(PortfolioPosition.id,),
    )
    return _page_response(
        [position_dict(db, position) for position in rows],
        page=page,
        page_size=page_size,
        total=total,
    )


@router.post("/portfolio")
def upsert_portfolio(
    position_input: PositionInput, db: Session = Depends(get_db)
) -> dict[str, Any]:
    instrument = _find_instrument(
        db, position_input.symbol.strip(), position_input.exchange
    )
    if not instrument:
        raise HTTPException(status_code=404, detail="instrument not found")
    position = db.scalar(
        select(PortfolioPosition).where(
            PortfolioPosition.instrument_id == instrument.id
        )
    )
    if not position:
        position = PortfolioPosition(instrument_id=instrument.id)
        db.add(position)
    position.shares = position_input.shares
    position.shares_integer = position_input.shares
    position.average_cost = position_input.average_cost
    position.stop_price = position_input.stop_price
    position.risk_budget = position_input.risk_budget
    position.note = position_input.note
    position.updated_at = utcnow()
    db.commit()
    db.refresh(position)
    return position_dict(db, position)


@router.delete("/portfolio/{position_id}")
def delete_portfolio(position_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    position = db.get(PortfolioPosition, position_id)
    if not position:
        raise HTTPException(status_code=404, detail="portfolio position not found")
    db.delete(position)
    db.commit()
    return {"status": "deleted", "id": position_id}


@router.get("/data-quality")
def data_quality(
    entity_type: str | None = None,
    status: str | None = None,
    q: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    limit: int | None = Query(
        default=None, ge=1, le=MAX_PAGE_SIZE, include_in_schema=False
    ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    page_size = _effective_page_size(page_size, limit)
    query = select(DataQuality)
    if entity_type:
        query = query.where(DataQuality.entity_type == entity_type)
    if status:
        query = query.where(DataQuality.status == status)
    if q and q.strip():
        needle = f"%{q.strip()}%"
        query = query.where(
            or_(
                DataQuality.entity_type.ilike(needle),
                DataQuality.entity_key.ilike(needle),
                DataQuality.status.ilike(needle),
                DataQuality.source.ilike(needle),
            )
        )
    rows, total = _paginate_query(
        db,
        query,
        page=page,
        page_size=page_size,
        order_by=(desc(DataQuality.as_of_date), desc(DataQuality.id)),
    )
    return _page_response(
        [quality_dict(item) for item in rows],
        page=page,
        page_size=page_size,
        total=total,
    )


@router.get("/raw-payloads")
def raw_payloads(
    ingestion_run_id: int | None = None,
    source: str | None = None,
    q: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    limit: int | None = Query(
        default=None, ge=1, le=MAX_PAGE_SIZE, include_in_schema=False
    ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    page_size = _effective_page_size(page_size, limit)
    query = select(RawPayload)
    if ingestion_run_id is not None:
        query = query.where(RawPayload.ingestion_run_id == ingestion_run_id)
    if source:
        query = query.where(RawPayload.source == source)
    if q and q.strip():
        needle = f"%{q.strip()}%"
        query = query.where(
            or_(
                RawPayload.source.ilike(needle),
                RawPayload.endpoint.ilike(needle),
                RawPayload.payload_path.ilike(needle),
                RawPayload.sha256.ilike(needle),
                RawPayload.data_as_of.ilike(needle),
            )
        )
    rows, total = _paginate_query(
        db,
        query,
        page=page,
        page_size=page_size,
        order_by=(desc(RawPayload.collected_at), desc(RawPayload.id)),
    )
    return _page_response(
        [raw_payload_dict(item) for item in rows],
        page=page,
        page_size=page_size,
        total=total,
    )


@router.get("/ingestion-runs")
def ingestion_runs(
    q: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    limit: int | None = Query(
        default=None, ge=1, le=MAX_PAGE_SIZE, include_in_schema=False
    ),
    include_metadata: bool = False,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    page_size = _effective_page_size(page_size, limit)
    query = select(IngestionRun)
    if not include_metadata:
        # A run's metadata is up to 10 MB (an official collect is about 300
        # KB); a 50-row page carried 24 MB (#462). The list leaves it out and
        # does not read the column; include_metadata=true returns it.
        query = query.options(defer(IngestionRun.metadata_json))
    if q and q.strip():
        needle = f"%{q.strip()}%"
        query = query.where(
            or_(
                IngestionRun.run_type.ilike(needle),
                IngestionRun.source.ilike(needle),
                IngestionRun.status.ilike(needle),
                IngestionRun.request_key.ilike(needle),
                IngestionRun.error.ilike(needle),
                IngestionRun.data_as_of.ilike(needle),
            )
        )
    rows, total = _paginate_query(
        db,
        query,
        page=page,
        page_size=page_size,
        order_by=(desc(IngestionRun.updated_at), desc(IngestionRun.id)),
    )
    items = []
    for run in rows:
        item: dict[str, Any] = {
            "id": run.id,
            "run_type": run.run_type,
            "source": run.source,
            "run_date": as_date(run.run_date),
            "status": run.status,
            "records": run.records,
            "error": run.error,
            "request_key": run.request_key,
            "data_as_of": run.data_as_of,
        }
        if include_metadata:
            item["metadata"] = run.metadata_json or {}
        item["started_at"] = as_utc_datetime(run.started_at)
        item["finished_at"] = as_utc_datetime(run.finished_at)
        item["updated_at"] = as_utc_datetime(run.updated_at)
        items.append(item)
    return _page_response(items, page=page, page_size=page_size, total=total)


@router.get("/backtest/summary")
def backtest_summary(
    run_id: int | None = None, db: Session = Depends(get_db)
) -> dict[str, Any]:
    """Expose technical backtest counts, explicitly separated by universe type."""

    return summarize_backtest(db, run_id)


@router.get("/backfill-runs")
def backfill_runs(
    q: str | None = Query(default=None),
    status: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    query = select(IngestionRun).where(IngestionRun.run_type == "backfill")
    if status:
        query = query.where(IngestionRun.status == status)
    if q and q.strip():
        needle = f"%{q.strip()}%"
        query = query.where(
            or_(
                IngestionRun.source.ilike(needle),
                IngestionRun.status.ilike(needle),
                IngestionRun.request_key.ilike(needle),
                IngestionRun.error.ilike(needle),
            )
        )
    rows, total = _paginate_query(
        db,
        query,
        page=page,
        page_size=page_size,
        order_by=(desc(IngestionRun.updated_at), desc(IngestionRun.id)),
    )
    return _page_response(
        [backfill_run_dict(item) for item in rows],
        page=page,
        page_size=page_size,
        total=total,
    )


@router.get("/backfill-runs/{run_id}")
def backfill_run_detail(run_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    result = get_backfill_run(db, run_id)
    if not result:
        raise HTTPException(status_code=404, detail="backfill run not found")
    return result


COVERAGE_INCLUDES = frozenset({"instrument_coverage"})


@router.get("/coverage")
def coverage(
    start_date: date | None = None,
    end_date: date | None = None,
    scope: str | None = Query(default=None),
    exchange: str | None = None,
    symbol: str | None = None,
    include: IncludeQuery = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    sections = _include_set(include or [], COVERAGE_INCLUDES)
    has_manifest = has_backfill_manifest(db)
    explicit_range = start_date is not None or end_date is not None
    latest = db.scalar(select(func.max(MarketBar.trading_date)))
    resolved_end = end_date or latest or date.today()
    if start_date is not None:
        resolved_start = start_date
    elif not has_manifest and not explicit_range:
        # A no-run snapshot has no bounded calendar to report.  Keep the
        # default response compact and tied to the observed cutoff.
        resolved_start = resolved_end
    else:
        resolved_start = resolved_end - timedelta(days=OFFICIAL_MAX_BACKFILL_DAYS)
    if resolved_start > resolved_end:
        raise HTTPException(
            status_code=422, detail="start_date must be on or before end_date"
        )

    target_keys: set[tuple[str, str]] | None = None
    scope_info: dict[str, Any] | None = None
    if scope:
        if scope.strip().lower() not in BACKFILL_SCOPES:
            raise HTTPException(status_code=422, detail="unsupported coverage scope")
        scope_info = resolve_backfill_scope(db, scope, resolved_start, resolved_end)
        target_keys = (
            None
            if scope_info["scope"] in {"market", "all"}
            else set(scope_info["target_keys"])
        )
    elif exchange or symbol:
        query = select(Instrument).where(Instrument.status == "active")
        if exchange:
            query = query.where(Instrument.exchange == exchange)
        if symbol:
            query = query.where(Instrument.symbol == symbol)
        target_keys = {
            (item.exchange, item.symbol)
            for item in db.scalars(query).all()
            if item.instrument_type in {"stock", "etf", "ipo"}
        }

    report = coverage_report(
        db,
        resolved_start,
        resolved_end,
        target_keys=target_keys,
        require_provenance=not has_manifest,
        include_calendar_dates=has_manifest or explicit_range,
    )
    report["scope"] = (
        scope_info["scope"]
        if scope_info
        else ("instrument_filter" if target_keys is not None else "market")
    )
    if "instrument_coverage" not in sections:
        # The summary is built from these rows; the page reads only the summary
        # and baseline, so the 2,000+ per-instrument rows ship on request (#601).
        del report["instrument_coverage"]
    return report


@router.get("/strategies")
def strategies(
    q: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    limit: int | None = Query(
        default=None, ge=1, le=MAX_PAGE_SIZE, include_in_schema=False
    ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    page_size = _effective_page_size(page_size, limit)
    query = select(StrategyVersion)
    if q and q.strip():
        needle = f"%{q.strip()}%"
        query = query.where(
            or_(
                StrategyVersion.name.ilike(needle),
                StrategyVersion.version.ilike(needle),
                StrategyVersion.kind.ilike(needle),
            )
        )
    rows, total = _paginate_query(
        db,
        query,
        page=page,
        page_size=page_size,
        order_by=(StrategyVersion.name, StrategyVersion.version, StrategyVersion.id),
    )
    items = [
        {
            "id": row.id,
            "name": row.name,
            "version": row.version,
            "formula_version": row.formula_version,
            "kind": row.kind,
            "active": row.active,
            "config": row.config_json or {},
            "canonical_config_snapshot": row.canonical_config_snapshot or {},
            "created_at": as_utc_datetime(row.created_at),
        }
        for row in rows
    ]
    return _page_response(items, page=page, page_size=page_size, total=total)


def configure_cors(app, origins=DEFAULT_CORS_ORIGINS) -> None:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        # The data date and version the front end keys its own cache on (#1666).
        expose_headers=list(EXPOSED_HEADERS),
    )
