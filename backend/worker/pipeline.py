from __future__ import annotations

import bisect
import copy
import json
import math
import re
import time
from collections import defaultdict
from dataclasses import asdict, dataclass, replace as replace_record
from datetime import date, datetime, timedelta, timezone
from statistics import median
from types import SimpleNamespace
from typing import Any, Callable, Iterable, Mapping, Sequence

from sqlalchemy import and_, desc, func, or_, select
from sqlalchemy.orm import Session, aliased
from sqlalchemy.orm.attributes import flag_modified

from app import chip_provenance
from app.raw_paths import payload_file, read_raw_bytes, read_raw_file
from app.chip_provenance import GroupProvenance
from app.clock import utcnow
from app.config import (
    MAX_GROUP_CANDIDATES,
    MIN_GROUP_CANDIDATES,
    MIN_GROUP_MEMBERS,
    OFFICIAL_MAX_BACKFILL_DAYS,
)
from app.db import SessionLocal, init_db
from app.domain import (
    ETF_CATEGORIES,
    GROUP_SCORE_WEIGHTS,
    HOT_GROUP_CONFIG,
    HOT_GROUP_LEGACY_VERSION,
    HOT_GROUP_VERSION,
    INSTITUTIONAL_FLOW_FORMULA_VERSION,
    NON_SECURITY_TYPES,
    OFFICIAL_INSTITUTIONAL_CHIP_SOURCES,
    SIGNAL_CONFIDENCE_SEMANTICS,
    TAIWAN_MARKET,
    RuleEvaluation,
    calculate_group_score,
    group_score_quality,
    instrument_eligibility,
    moving_average,
    signal_confidence_semantics,
    validate_signal_levels,
    validate_signal_status_transition,
)
from app.models import (
    ChipSnapshot,
    CorporateAction,
    DataQuality,
    Event,
    FundamentalSnapshot,
    GroupDailyScore,
    GroupDailyScoreArchive,
    GroupMembership,
    IngestionRun,
    Instrument,
    MarginList,
    MarketBar,
    MonthlyRevenue,
    RawPayload,
    Signal,
    SignalEvaluation,
    SignalSettlement,
    StrategyVersion,
    TechnicalFeature,
    ThemeGroup,
)
from app import margin_lists, margin_zero_base
from app.news import (
    full_projection_reason,
    project_news,
    project_touched_news,
    projection_checkpoint,
)
from app.news_list import update_news_list
from app.signal_versions import BACKTEST_PREFIX
from app.strategies import (
    REGISTRY,
    SignalLevels,
    Strategy,
    StrategyInputs,
    canonical_config_snapshot,
    canonical_configs,
)
from app.taxonomy import (
    INDUSTRY_DISPLAY_ZH,
    canonical_group_id,
    canonical_industry_label,
)
from app.theme_table import THEME_CANDIDATE_GROUP_TYPE, THEME_GROUP_TYPE
from app.tracking import (
    EXECUTION_SLIPPAGE_BPS,
    ROUND_TRIP_TRANSACTION_COST_BPS,
    TRACKING_RULES,
    TRACKING_RULES_V1,
    TRACKING_RULES_V2,
    TRACKING_WINDOW_SESSIONS,
    TrackBar,
    TrackLevels,
    settle,
    track_path,
)
from app.trading_calendar import NextSession, next_session
from worker import mops_events
from app.indicators import is_synthetic_bar
from app.coverage import SESSION_BASIS_START, verified_taiex_sessions
from app.history_settings import create_unmatched_instruments
from worker.emerging_issuers import store_emerging_issuers
from worker.futures_bars import store_futures_bars
from worker.index_bars import INDEX_BAR_SOURCES, store_index_bars, warnings_for
from worker.market_summary import store_market_summaries
from worker.margin_lists import MarginListError, sync_margin_lists
from worker.no_trade_days import NoTradeDayError, sync_no_trade_days
from worker.sources import (
    ActionRecord,
    BarRecord,
    EventRecord,
    FetchedPayload,
    FundamentalRecord,
    InstrumentRecord,
    OfficialDataError,
    OFFICIAL_WEEKEND_SESSIONS,
    OfficialMarketDataAdapter,
    OfficialBatch,
    taipei_today,
    TWSE_CHIP_ENDPOINT,
    TWSE_LISTED_ENDPOINT,
    TWSE_NEW_LISTING_ENDPOINT,
    TPEX_CHIP_ENDPOINT,
    TPEX_CHIP_HISTORY_ENDPOINT,
    TPEX_DAILY_ENDPOINT,
    TPEX_LISTED_ENDPOINT,
    TWSE_ETF_ENDPOINT,
    TPEX_ETF_ENDPOINT,
    TPEX_HISTORY_API,
    TWSE_DAILY_HISTORY_ENDPOINT,
    _announcement_time,
    _is_recent_listing,
    _require_reported_date,
    parse_number,
    _rows,
    ensure_raw_file,
    raw_file_state,
    warn_raw,
    _text,
)

# Longest normalized-price window a technical feature reads (ma60).
FEATURE_LOOKBACK_BARS = 60
# analyze commits derived rows every this many instruments so the SQLite
# write lock is held only briefly (other jobs wait at most busy_timeout).
ANALYZE_COMMIT_BATCH = 200


def latest_weekday(value: date | None = None) -> date:
    current = value or date.today()
    while current.weekday() >= 5:
        current -= timedelta(days=1)
    return current


def business_days(end: date, count: int) -> list[date]:
    values: list[date] = []
    cursor = end
    while len(values) < count:
        if cursor.weekday() < 5:
            values.append(cursor)
        cursor -= timedelta(days=1)
    return list(reversed(values))


def _as_datetime(value: str | None, fallback: date | None = None) -> datetime | None:
    if value:
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(
                tzinfo=None
            )
        except ValueError:
            try:
                return datetime.combine(
                    date.fromisoformat(value[:10]), datetime.min.time()
                )
            except ValueError:
                pass
    return datetime.combine(fallback, datetime.min.time()) if fallback else None


def _safe_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _effective_memberships(
    db: Session, group_id: str, score_date: date
) -> list[tuple[GroupMembership, Instrument]]:
    rows = db.execute(
        select(GroupMembership, Instrument)
        .join(Instrument, Instrument.id == GroupMembership.instrument_id)
        .where(
            GroupMembership.group_id == group_id,
            GroupMembership.valid_from <= score_date,
            (
                GroupMembership.valid_to.is_(None)
                | (GroupMembership.valid_to >= score_date)
            ),
            Instrument.status == "active",
        )
    ).all()
    # Overlapping historical snapshots are possible in legacy imports.  Use
    # the latest effective period once, without deleting the old membership.
    deduped: dict[int, tuple[GroupMembership, Instrument]] = {}
    for membership, instrument in rows:
        previous = deduped.get(instrument.id)
        if previous is None or membership.valid_from > previous[0].valid_from:
            deduped[instrument.id] = (membership, instrument)
    return list(deduped.values())


def get_or_create_instrument(
    db: Session,
    symbol: str,
    name: str,
    instrument_type: str,
    etf_category: str | None,
    listing_date: date | None,
    *,
    exchange: str = "TWSE",
    industry: str | None = None,
    source: str | None = None,
    current: bool = True,
) -> Instrument:
    """The stored instrument of the code, created from these values if missing.

    ``current=False`` (Issue #838): the official lists were fetched today but
    describe a session in the past (a backfill or a re-run of an old date).
    Their ``ipo`` classification is relative to that session, and a code they
    list is listed today, not on it; so an existing instrument keeps its
    ``instrument_type`` and ``status``, and only a new instrument takes them.
    It keeps a stored ``listing_date`` too (Issue #848): the daily catchup runs
    before the day's collect, and the new listing membership sync tells a
    revised official date by the stored one, so only a current collect adopts
    a new date; a historical one fills an empty one.
    """

    item = db.scalar(
        select(Instrument).where(
            Instrument.market == "TW",
            Instrument.exchange == exchange,
            Instrument.symbol == symbol,
        )
    )
    if item:
        # Do not overwrite a legacy name or historical classification with an
        # empty value.  Official refreshes may update the mutable fields.
        if name and (not item.name or source == "official"):
            item.name = name
        if source == "official":
            item.exchange = exchange
            if current:
                item.instrument_type = instrument_type
            item.etf_category = etf_category
            item.industry = industry or item.industry
            if current or item.listing_date is None:
                item.listing_date = listing_date or item.listing_date
            # Being listed again ends delisted/transferred; dormant (listed but
            # without quote rows) ends only when a quote row returns.
            if current and item.status != "dormant":
                item.status = "active"
        return item
    item = Instrument(
        market="TW",
        exchange=exchange,
        symbol=symbol,
        name=name or symbol,
        instrument_type=instrument_type,
        etf_category=etf_category,
        industry=industry,
        listing_date=listing_date,
        is_watchlisted=symbol in {"2881", "2603", "2330"},
        status="active",
    )
    db.add(item)
    db.flush()
    return item


def _ensure_membership(
    db: Session,
    group_id: str,
    instrument_id: int,
    valid_from: date,
    *,
    source: str,
) -> None:
    exists = db.scalar(
        select(GroupMembership).where(
            GroupMembership.group_id == group_id,
            GroupMembership.instrument_id == instrument_id,
            GroupMembership.valid_from == valid_from,
        )
    )
    if not exists:
        db.add(
            GroupMembership(
                group_id=group_id,
                instrument_id=instrument_id,
                valid_from=valid_from,
                role="member",
                confidence=1.0,
                source=source,
            )
        )


def _action_factor_by_bar(
    db: Session, instrument_id: int, bars: list[MarketBar]
) -> list[float]:
    """Return the raw price-basis factor effective at each bar date.

    A factor maps the signal-date basis to the raw basis at the bar date.  A
    split action is therefore included on the ex-date bar itself, while an
    action after a score date can never affect that score's history.

    The actions are ordered by date, so the ones effective at a bar are a
    prefix of them; the factor is computed once per prefix length (#509)
    instead of once per bar, from the same list as a per-bar rebuild.
    """

    if not bars:
        return []
    actions = db.scalars(
        select(CorporateAction)
        .where(
            CorporateAction.instrument_id == instrument_id,
            CorporateAction.action_date <= bars[-1].trading_date,
        )
        .order_by(CorporateAction.action_date, CorporateAction.id)
    ).all()
    return _action_factors_from(list(actions), bars)


def actions_by_instrument(
    db: Session, instrument_ids: Iterable[int], until: date
) -> dict[int, list[CorporateAction]]:
    """The corporate actions of every one of INSTRUMENT_IDS dated on or before UNTIL,
    each list in ``_action_factor_by_bar``'s order (date, then id): one query per
    chunk instead of one per instrument (#1709)."""

    ids = sorted(set(instrument_ids))
    out: dict[int, list[CorporateAction]] = {}
    for start in range(0, len(ids), _ACTION_QUERY_BATCH):
        for action in db.scalars(
            select(CorporateAction)
            .where(
                CorporateAction.instrument_id.in_(
                    ids[start : start + _ACTION_QUERY_BATCH]
                ),
                CorporateAction.action_date <= until,
            )
            .order_by(
                CorporateAction.instrument_id,
                CorporateAction.action_date,
                CorporateAction.id,
            )
        ):
            out.setdefault(action.instrument_id, []).append(action)
    return out


def action_factors_by_bar_batched(
    actions: Sequence[CorporateAction], bars: Sequence[Any]
) -> list[float]:
    """``_action_factor_by_bar`` of one instrument from ACTIONS read beforehand
    (``actions_by_instrument``, which may reach past the instrument's last bar):
    the same factors, the actions after ``bars[-1]`` left out as that query does."""

    if not bars:
        return []
    last = bars[-1].trading_date
    return _action_factors_from([a for a in actions if a.action_date <= last], bars)


_ACTION_QUERY_BATCH = 500


def _action_factors_from(
    actions: list[CorporateAction], bars: Sequence[Any]
) -> list[float]:
    """The body of ``_action_factor_by_bar`` after its query: ACTIONS are the
    instrument's actions up to the last bar, ordered by date then id."""

    fallback_reference_prices: dict[date, float] = {}
    for action in actions:
        if action.reference_price is not None:
            continue
        previous = next(
            (
                candidate
                for candidate in reversed(bars)
                if candidate.trading_date < action.action_date
                and _safe_float(candidate.close) is not None
            ),
            None,
        )
        if previous and previous.close > 0:
            fallback_reference_prices[action.action_date] = previous.close
    action_dates = [action.action_date for action in actions]
    factor_by_prefix: dict[int, float] = {}
    factors: list[float] = []
    for bar in bars:
        prefix = bisect.bisect_right(action_dates, bar.trading_date)
        if prefix not in factor_by_prefix:
            factor, _applied = _corporate_action_factor(
                actions[:prefix],
                fallback_reference_prices=fallback_reference_prices,
            )
            factor_by_prefix[prefix] = (
                factor if math.isfinite(factor) and factor > 0 else 1.0
            )
        factors.append(factor_by_prefix[prefix])
    return factors


# The market_bars columns the score-date history consumers read (#509).
_HISTORY_COLUMNS = (
    MarketBar.trading_date,
    MarketBar.open,
    MarketBar.high,
    MarketBar.low,
    MarketBar.close,
    MarketBar.adj_close,
    MarketBar.volume,
    MarketBar.is_suspended,
)


def _normalized_history_for_score_date(
    db: Session,
    instrument_id: int,
    score_date: date,
    *,
    columns_only: bool = False,
) -> tuple[list[Any], dict[date, dict[str, float]], float]:
    """Normalize all pre-score raw OHLC to the score-date raw price basis.

    ``columns_only`` returns rows of ``_HISTORY_COLUMNS`` (same values,
    attribute access) instead of ``MarketBar`` objects: the group scores read
    each member's whole history, and building ORM objects was most of their
    time (#509).  Callers flush first, so the rows equal the session's bars.
    """

    query = (select(*_HISTORY_COLUMNS) if columns_only else select(MarketBar)).where(
        MarketBar.instrument_id == instrument_id,
        MarketBar.trading_date <= score_date,
    )
    query = query.order_by(MarketBar.trading_date)
    bars = db.execute(query).all() if columns_only else db.scalars(query).all()
    factors = _action_factor_by_bar(db, instrument_id, bars)
    if not bars:
        return [], {}, 1.0
    score_factor = factors[-1] if factors else 1.0
    normalized: dict[date, dict[str, float]] = {}
    for bar, bar_factor in zip(bars, factors):
        ratio = score_factor / bar_factor if bar_factor > 0 else 1.0
        # An index day may keep an unpublished open/high/low empty (#552).
        normalized[bar.trading_date] = {
            "open": None if bar.open is None else bar.open * ratio,
            "high": None if bar.high is None else bar.high * ratio,
            "low": None if bar.low is None else bar.low * ratio,
            "close": bar.close * ratio,
            # Official adapters intentionally preserve adj_close as the raw
            # close.  Derived consumers use this explicit normalized value.
            "adj_close": bar.close * ratio,
            "factor_bar_to_score": ratio,
        }
    return bars, normalized, score_factor


def _extreme(pick: Callable[..., float], values: list[float | None]) -> float | None:
    """``max``/``min`` of the window rounded to 6 places; None when it is empty
    or holds an unpublished index high/low (#552)."""

    if not values or None in values:
        return None
    return round(pick(values), 6)


def _calculate_features(
    db: Session,
    instrument: Instrument,
    *,
    as_of_date: date | None = None,
    capture: Any = None,
    capture_date: date | None = None,
) -> None:
    bars = db.scalars(
        select(MarketBar)
        .where(
            MarketBar.instrument_id == instrument.id,
            *([MarketBar.trading_date <= as_of_date] if as_of_date is not None else []),
        )
        .order_by(MarketBar.trading_date)
    ).all()
    factors = _action_factor_by_bar(db, instrument.id, bars)
    existing = {
        feature.trading_date: feature
        for feature in db.scalars(
            select(TechnicalFeature).where(
                TechnicalFeature.instrument_id == instrument.id,
                *(
                    [TechnicalFeature.trading_date <= as_of_date]
                    if as_of_date is not None
                    else []
                ),
            )
        )
    }
    volumes = [item.volume for item in bars]
    # Each bar's history is normalized to that bar's own factor.  Factors
    # only change on corporate actions, so the series are built once per
    # distinct factor, with the same expression as a per-bar rebuild.
    series_by_factor: dict[float, tuple[list[float], list[float], list[float]]] = {}
    for index, bar in enumerate(bars):
        score_factor = factors[index] if factors else 1.0
        series = series_by_factor.get(score_factor)
        if series is None:
            # An index day without a published high/low keeps None (#552).
            series = tuple(
                [
                    None
                    if getattr(item, field) is None
                    else getattr(item, field) * score_factor / (factor or 1.0)
                    for item, factor in zip(bars, factors)
                ]
                for field in ("close", "high", "low")
            )
            series_by_factor[score_factor] = series
        # Only the last FEATURE_LOOKBACK_BARS normalized bars feed the
        # features below; ``index`` still counts the full history.
        start = max(0, index + 1 - FEATURE_LOOKBACK_BARS)
        closes, highs, lows = (values[start : index + 1] for values in series)
        prior_volumes = volumes[max(0, index - 20) : index]
        prior_20_volumes = prior_volumes if index >= 20 else []
        if bar.volume is None or None in prior_20_volumes:
            # An index day without a published volume (#552): no ratio.
            prior_20_volumes = []
        ma20 = moving_average(closes, 20)
        ma60 = moving_average(closes, 60)
        atr_values = [
            high - low
            for high, low in zip(highs[-14:], lows[-14:])
            if high is not None and low is not None
        ]
        if len(atr_values) < len(highs[-14:]):
            atr_values = []
        ma5 = moving_average(closes, 5)
        feature_values: dict[str, Any] = {
            "return_1d": round(closes[-1] / closes[-2] - 1, 8)
            if index >= 1 and closes[-2]
            else None,
            "return_5d": round(closes[-1] / closes[-6] - 1, 8)
            if index >= 5 and closes[-6]
            else None,
            "return_20d": round(closes[-1] / closes[-21] - 1, 8)
            if index >= 20 and closes[-21]
            else None,
            "ma5": round(ma5, 6) if ma5 is not None else None,
            "ma20": round(ma20, 6) if ma20 is not None else None,
            "ma60": round(ma60, 6) if ma60 is not None else None,
            "high_20d": _extreme(max, highs[-20:]),
            "low_20d": _extreme(min, lows[-20:]),
            "prior_high_20d": _extreme(max, highs[-21:-1]) if index >= 20 else None,
            "prior_low_20d": _extreme(min, lows[-21:-1]) if index >= 20 else None,
            "atr14": round(sum(atr_values) / len(atr_values), 6)
            if atr_values
            else None,
            "volume": int(bar.volume) if bar.volume is not None else None,
            "volume_ratio_20d": (
                round(bar.volume / (sum(prior_20_volumes) / len(prior_20_volumes)), 6)
                if prior_20_volumes and sum(prior_20_volumes) > 0
                else None
            ),
            "bar_count": index + 1,
            "bar_count_60d": index + 1,
            "source": bar.source,
            "price_basis": "score_date_raw_basis",
            "corporate_action_factor_signal_to_score_raw": score_factor,
            "corporate_actions_applied_through": bar.trading_date.isoformat(),
        }
        feature = existing.get(bar.trading_date)
        if not feature:
            feature = TechnicalFeature(
                instrument_id=instrument.id,
                trading_date=bar.trading_date,
                features_json=feature_values,
                source="derived",
            )
            db.add(feature)
        elif feature.features_json != feature_values:
            # An equal value would not be written anyway (the JSON type
            # compares with ==); skipping it keeps the row out of the
            # session's dirty set so unchanged history is not held in memory.
            feature.features_json = feature_values
        if (
            capture is not None
            and capture_date == bar.trading_date
            and getattr(capture, "input_provenance", None)
            == "selected-bar-prior-volumes/v1"
        ):
            db.flush()
            capture.freeze_prior_volumes(
                db,
                instrument=instrument,
                feature=feature,
                bars=bars,
                index=index,
                target_date=bar.trading_date,
                projected_values=[int(value) for value in prior_volumes[-20:]],
            )


def _prior_20_window(
    db: Session, instrument_id: int, trading_date: date
) -> dict[str, list]:
    """The up-to-20 bars before ``trading_date``, derived from market_bars.

    Same values technical_features used to store as prior_20_highs/volumes:
    highs in the trading date's raw basis rounded to 6 places, raw int volumes.
    """
    bars = db.scalars(
        select(MarketBar)
        .where(
            MarketBar.instrument_id == instrument_id,
            MarketBar.trading_date <= trading_date,
        )
        .order_by(MarketBar.trading_date)
    ).all()
    factors = _action_factor_by_bar(db, instrument_id, bars)
    score_factor = factors[-1] if factors else 1.0
    prior = [
        (bar, factor)
        for bar, factor in zip(bars, factors)
        if bar.trading_date < trading_date
    ][-20:]
    return {
        "highs": [
            round(bar.high * score_factor / (factor or 1.0), 6) for bar, factor in prior
        ],
        "volumes": [int(bar.volume) for bar, _factor in prior],
    }


def _benchmark_session_dates(
    db: Session, benchmark_id: int, score_date: date
) -> list[date]:
    """The benchmark's last 20 sessions through ``score_date``: the catalyst window.

    TAIEX rows before the stock history (``SESSION_BASIS_START``, Issue #563)
    are index history only; they never enter a window of the stocks.
    """

    return [
        day
        for day in _effective_trading_dates(db, benchmark_id, score_date, 20)
        if day >= SESSION_BASIS_START
    ]


def _benchmark_instrument(db: Session) -> Instrument | None:
    return db.scalar(
        select(Instrument)
        .where(
            Instrument.symbol == "TAIEX",
            Instrument.instrument_type == "index",
            Instrument.status == "active",
        )
        .limit(1)
    )


def _price_return_bars(
    bars: list[Any],
    score_date: date,
    normalized: dict[date, dict[str, float]] | None = None,
    *,
    last: int | None = None,
) -> list[Any]:
    """The bars ``_price_return`` counts sessions over, in date order.

    ``last`` keeps only the newest ``last`` of them, scanning from the end of
    the date-ordered ``bars``; it serves every window below ``last`` (#509).
    """

    def usable(bar: Any) -> Any:
        return (
            bar.trading_date <= score_date
            and not bar.is_suspended
            and (
                normalized.get(bar.trading_date, {}).get("close", bar.close)
                if normalized
                else (bar.close or bar.adj_close)
            )
        )

    if last is None:
        return [bar for bar in bars if usable(bar)]
    tail: list[Any] = []
    for bar in reversed(bars):
        if len(tail) >= last:
            break
        if usable(bar):
            tail.append(bar)
    tail.reverse()
    return tail


def _price_return(
    bars: list[Any],
    score_date: date,
    window: int,
    normalized: dict[date, dict[str, float]] | None = None,
    *,
    usable: list[Any] | None = None,
) -> float | None:
    """``window``-session close return up to ``score_date``.

    ``usable`` is ``_price_return_bars`` of the same arguments, passed when
    one history serves several windows (#509).
    """

    if usable is None:
        usable = _price_return_bars(bars, score_date, normalized)
    if len(usable) < window + 1:
        return None
    current = (
        normalized.get(usable[-1].trading_date, {}).get("close", usable[-1].close)
        if normalized
        else (usable[-1].close or usable[-1].adj_close)
    )
    previous = (
        normalized.get(usable[-window - 1].trading_date, {}).get(
            "close", usable[-window - 1].close
        )
        if normalized
        else (usable[-window - 1].close or usable[-window - 1].adj_close)
    )
    if not current or not previous:
        return None
    return current / previous - 1.0


def _returns_by_window(
    db: Session, instrument_id: int, score_date: date
) -> dict[int, float | None]:
    bars, normalized, _score_factor = _normalized_history_for_score_date(
        db, instrument_id, score_date
    )
    return {
        window: _price_return(bars, score_date, window, normalized)
        for window in (1, 5, 20)
    }


def _effective_trading_dates(
    db: Session,
    instrument_id: int,
    score_date: date,
    window: int = 20,
    *,
    history: list[Any] | None = None,
) -> list[date]:
    """The last ``window`` non-suspended bar dates up to ``score_date``.

    ``history`` is the instrument's bars or history rows up to ``score_date``
    in date order (``_normalized_history_for_score_date``); the dates are
    then taken from it instead of a query, with the same suspension rule
    (#509).
    """

    if history is not None:
        dates: list[date] = []
        for bar in reversed(history):
            if len(dates) >= window:
                break
            if not bar.is_suspended:
                dates.append(bar.trading_date)
        return list(reversed(dates))
    rows = db.scalars(
        select(MarketBar.trading_date)
        .where(
            MarketBar.instrument_id == instrument_id,
            MarketBar.trading_date <= score_date,
            (MarketBar.is_suspended.is_(False) | MarketBar.is_suspended.is_(None)),
        )
        .order_by(desc(MarketBar.trading_date))
        .limit(window)
    ).all()
    return list(reversed(rows))


def _validated_flow_and_volume_inputs(
    db: Session,
    instrument_id: int,
    score_date: date,
) -> tuple[float, list[float]] | None:
    """Return validated five-session flow and twenty-session volume inputs.

    Both the hot_group and strategy consumers must read the same complete,
    finite source observations: five-day net flow in shares and the
    inclusive-of-signal-day twenty-session volume in shares (the
    institutional-flow/v2 formula).  A missing chip component, chip session,
    bar, or a non-finite or non-positive volume makes the result unavailable
    instead of silently turning absent data into a neutral zero.
    """

    inputs = _flow_and_volume_inputs(db, instrument_id, score_date, None)
    return None if inputs is None else (inputs[0], inputs[1])


def _official_institutional_file_evidence(
    db: Session, trading_date: date
) -> dict[str, int]:
    """Return, per exchange, a raw payload proving that day's official institutional file was received.

    Rows from the official institutional parsers exist only after the report
    date matched the request (``sources._require_reported_date``), so one such
    chip row linked to a raw payload of that endpoint and date is the evidence.
    """

    # The current TPEx session's file may be the OpenAPI table (Issue #579).
    endpoints = {
        "TWSE": {TWSE_CHIP_ENDPOINT},
        "TPEx": {TPEX_CHIP_HISTORY_ENDPOINT, TPEX_CHIP_ENDPOINT},
    }
    rows = db.execute(
        select(
            Instrument.exchange,
            ChipSnapshot.source,
            RawPayload.id,
            RawPayload.endpoint,
            RawPayload.data_as_of,
        )
        .join(Instrument, Instrument.id == ChipSnapshot.instrument_id)
        .join(RawPayload, RawPayload.id == ChipSnapshot.raw_payload_id)
        .where(ChipSnapshot.trading_date == trading_date)
        .distinct()
    ).all()
    evidence: dict[str, int] = {}
    for exchange, source, raw_id, endpoint, data_as_of in rows:
        if (
            exchange in OFFICIAL_INSTITUTIONAL_CHIP_SOURCES
            and (source or "").split("+")[0]
            == OFFICIAL_INSTITUTIONAL_CHIP_SOURCES[exchange]
            and (endpoint or "").split("?", 1)[0] in endpoints[exchange]
            and data_as_of == trading_date.isoformat()
        ):
            evidence[exchange] = min(raw_id, evidence.get(exchange, raw_id))
    return evidence


def _flow_and_volume_inputs(
    db: Session,
    instrument_id: int,
    score_date: date,
    absent_evidence: Callable[[date], int | None] | None,
    *,
    history: list[Any] | None = None,
) -> tuple[float, list[float], list[dict[str, Any]]] | None:
    """Shared body of the flow inputs; ``absent_evidence`` enables the hot_group 1.1.0 rule.

    Without it (strategies, candidates) any missing chip row or component is
    unavailable.  With it, a session whose chip row is missing or carries only
    margin data counts as zero net flow when ``absent_evidence(day)`` returns
    the raw payload id of that day's received official file; each such day is
    returned with its evidence.  A row from the official file with a null
    component stays unavailable.  ``history`` (the bars up to ``score_date``)
    supplies the dates and volumes instead of two queries (#509).
    """

    dates = _effective_trading_dates(db, instrument_id, score_date, 20, history=history)
    if len(dates) != 20:
        return None
    if history is not None:
        wanted = set(dates)
        bars = [bar for bar in history if bar.trading_date in wanted]
    else:
        bars = db.scalars(
            select(MarketBar).where(
                MarketBar.instrument_id == instrument_id,
                MarketBar.trading_date.in_(dates),
            )
        ).all()
    bars_by_date = {bar.trading_date: bar for bar in bars}
    if len(bars_by_date) != len(dates):
        return None
    volumes: list[float] = []
    for trading_date in dates:
        volume = _safe_float(bars_by_date[trading_date].volume)
        if volume is None or volume <= 0:
            return None
        volumes.append(volume)

    chip_dates = dates[-5:]
    chips = db.scalars(
        select(ChipSnapshot).where(
            ChipSnapshot.instrument_id == instrument_id,
            ChipSnapshot.trading_date.in_(chip_dates),
        )
    ).all()
    chips_by_date = {chip.trading_date: chip for chip in chips}
    if absent_evidence is None and len(chips_by_date) != len(chip_dates):
        return None
    flow = 0.0
    absent: list[dict[str, Any]] = []
    for trading_date in chip_dates:
        chip = chips_by_date.get(trading_date)
        components = (
            (
                _safe_float(chip.foreign_buy),
                _safe_float(chip.trust_buy),
                _safe_float(chip.dealer_buy),
            )
            if chip is not None
            else (None, None, None)
        )
        if all(component is not None for component in components):
            flow += sum(component for component in components if component is not None)
            continue
        if absent_evidence is None:
            return None
        from_official_file = chip is not None and (chip.source or "").split("+")[
            0
        ] in set(OFFICIAL_INSTITUTIONAL_CHIP_SOURCES.values())
        if from_official_file or any(component is not None for component in components):
            return None
        raw_payload_id = absent_evidence(trading_date)
        if raw_payload_id is None:
            return None
        absent.append(
            {
                "trading_date": trading_date.isoformat(),
                "evidence_raw_payload_id": raw_payload_id,
            }
        )
    return flow, volumes, absent


def _hot_group_flow_with_absent_evidence(
    db: Session,
    instrument_id: int,
    score_date: date,
    absent_evidence: Callable[[date], int | None] | None,
    *,
    history: list[Any] | None = None,
) -> tuple[float | None, list[dict[str, Any]]]:
    """Return the hot_group flow ratio and the sessions counted as absent from the official file."""

    inputs = _flow_and_volume_inputs(
        db, instrument_id, score_date, absent_evidence, history=history
    )
    if inputs is None:
        return None, []
    flow, volumes, absent = inputs
    denominator = sum(volumes)
    return (flow / denominator if denominator > 0 else None), absent


def _hot_group_institutional_flow_ratio(
    db: Session,
    instrument_id: int,
    score_date: date,
    absent_evidence: Callable[[date], int | None] | None = None,
) -> float | None:
    """Compute hot_group_v1 flow: five-day flow / twenty-day volume sum (shares)."""

    return _hot_group_flow_with_absent_evidence(
        db, instrument_id, score_date, absent_evidence
    )[0]


def _strategy_institutional_flow_to_average_volume_ratio(
    db: Session,
    instrument_id: int,
    score_date: date,
) -> float | None:
    """Compute strategy-v1 flow: five-day flow / average twenty-day volume (shares)."""

    inputs = _validated_flow_and_volume_inputs(db, instrument_id, score_date)
    if inputs is None:
        return None
    flow, volumes = inputs
    average_volume = sum(volumes) / len(volumes)
    return flow / average_volume if average_volume > 0 else None


def _margin_window_balances(
    db: Session,
    instrument_id: int,
    score_date: date,
    *,
    history: list[Any] | None = None,
) -> tuple[Any, Any] | None:
    """(T-5, T) margin balances of the six sessions; None without six chip rows."""

    dates = _effective_trading_dates(db, instrument_id, score_date, 6, history=history)
    if len(dates) < 6:
        return None
    chips = db.scalars(
        select(ChipSnapshot)
        .where(
            ChipSnapshot.instrument_id == instrument_id,
            ChipSnapshot.trading_date.in_(dates),
        )
        .order_by(ChipSnapshot.trading_date)
    ).all()
    if len(chips) < 6:
        return None
    return chips[0].margin_balance, chips[-1].margin_balance


def _margin_change_ratio(
    db: Session,
    instrument_id: int,
    score_date: date,
    *,
    history: list[Any] | None = None,
) -> float | None:
    balances = _margin_window_balances(db, instrument_id, score_date, history=history)
    if balances is None:
        return None
    first, last = balances
    if first in (None, 0) or last is None:
        return None
    return (last - first) / abs(first)


def _margin_zero_base(
    db: Session, instrument_id: int, score_date: date, ratio: float | None
) -> str | None:
    """app.margin_zero_base state of a ratio without a base (#404); None otherwise.

    Same six sessions and chip rows as ``_margin_change_ratio``; read only
    when there is no ratio.
    """

    if _safe_float(ratio) is not None:
        return None
    balances = _margin_window_balances(db, instrument_id, score_date)
    return None if balances is None else margin_zero_base.zero_base_state(*balances)


# (exchange, session) -> (margin_lists id, raw payload id, codes); a list row
# is re-read when its raw payload changed.  Cleared at the start of every
# analyze and backtest, so a process never reads another database's lists.
_MARGIN_LIST_CACHE: dict[tuple[str, date], tuple[int, int, frozenset[str]]] = {}


def _margin_list_codes(db: Session, exchange: str, day: date) -> frozenset[str] | None:
    """The codes of the stored official margin-trading list; None without one."""

    row = db.execute(
        select(MarginList.id, MarginList.raw_payload_id).where(
            MarginList.exchange == exchange, MarginList.trading_date == day
        )
    ).first()
    if row is None:
        return None
    cached = _MARGIN_LIST_CACHE.get((exchange, day))
    if cached is not None and cached[:2] == (row.id, row.raw_payload_id):
        return cached[2]
    members = db.scalar(select(MarginList.members_json).where(MarginList.id == row.id))
    codes = frozenset(members or {})
    _MARGIN_LIST_CACHE[(exchange, day)] = (row.id, row.raw_payload_id, codes)
    return codes


def _margin_financing(
    db: Session, instrument: Instrument, signal_date: date, ratio: float | None
) -> str:
    """app.margin_lists state of the margin condition on ``signal_date`` (#392).

    The lists are those of the ratio's sessions (``_margin_change_ratio``);
    they are read only when there is no ratio.
    """

    if _safe_float(ratio) is not None:
        return margin_lists.APPLICABLE
    dates = _effective_trading_dates(
        db, instrument.id, signal_date, margin_lists.WINDOW_SESSIONS
    )
    if not dates or dates[-1] != signal_date:
        return margin_lists.MISSING
    return margin_lists.margin_financing_state(
        instrument.symbol,
        ratio,
        [_margin_list_codes(db, instrument.exchange, day) for day in dates],
    )


def _allowed_group_members(
    group: ThemeGroup, members: list[tuple[GroupMembership, Instrument]]
) -> list[tuple[GroupMembership, Instrument]]:
    group_name = group.name.lower()
    is_etf_group = (
        group.group_type in {"etf", "instrument_theme"} or "etf" in group_name
    )
    if is_etf_group:
        return [
            (membership, instrument)
            for membership, instrument in members
            if instrument.instrument_type == "etf"
            and instrument.etf_category in ETF_CATEGORIES
        ]
    return [
        (membership, instrument)
        for membership, instrument in members
        if instrument.instrument_type in {"stock", "ipo"}
    ]


def _group_board(group: ThemeGroup) -> str | None:
    """Ranking board: official industries and themes are ranked separately.

    Other stock groups (e.g. new listings) form their own board; ETF groups
    stay partitioned by category.  Unreviewed theme candidates are never scored.
    """
    if group.group_type == THEME_CANDIDATE_GROUP_TYPE:
        return None
    if group.group_type in {"etf", "instrument_theme"} or "etf" in group.name.lower():
        return "etf"
    if group.group_type == "official_industry":
        return "industry"
    if group.group_type == THEME_GROUP_TYPE:
        return "theme"
    return "other"


def _percentile(value: float | None, peers: list[float | None]) -> float | None:
    if value is None:
        return None
    valid = sorted(item for item in peers if item is not None and math.isfinite(item))
    if not valid:
        return None
    if len(valid) == 1:
        return 0.5
    less = sum(item < value for item in valid)
    equal = sum(item == value for item in valid)
    return max(0.0, min(1.0, (less + (equal - 1) / 2) / (len(valid) - 1)))


CATALYST_ANSWERED_STATES = frozenset({"verified", "empty"})
CATALYST_WINDOW_SESSIONS = 20


def _catalyst_coverage(
    states: dict[date, str], trading_dates: list[date]
) -> dict[str, Any]:
    """Dated event coverage of a catalyst window (hot_group_v1 1.3.0, #453/#474).

    The window is complete only when it has all 20 sessions and every one is
    a dated answer (``verified`` or ``empty``,
    ``worker.mops_events.event_coverage_states``); a shorter TAIEX history, or
    a ``partial`` or ``unqueried`` session, leaves the catalyst null (#474).
    1.2.0 (#453) also called a window of fewer sessions complete.
    """

    counts: dict[str, int] = defaultdict(int)
    unanswered: list[str] = []
    for day in trading_dates:
        state = states.get(day, "unqueried")
        counts[state] += 1
        if state not in CATALYST_ANSWERED_STATES:
            unanswered.append(day.isoformat())
    return {
        "window": (
            [trading_dates[0].isoformat(), trading_dates[-1].isoformat()]
            if trading_dates
            else []
        ),
        "sessions": len(trading_dates),
        "states": dict(sorted(counts.items())),
        "complete": len(trading_dates) == CATALYST_WINDOW_SESSIONS and not unanswered,
        "unanswered_dates": unanswered,
    }


CATALYST_EVENT_SOURCES = frozenset(
    {"mops_material_information", "twse_tpex_official_announcement", "issuer_filing"}
)
CATALYST_WINDOW_WEIGHTS = ((1, 0.50), (5, 0.30), (20, 0.20))


def _catalyst_value(
    db: Session,
    instrument_ids: list[int],
    trading_dates: list[date],
    coverage: dict[str, Any],
    events_through_id: int,
) -> tuple[float | None, dict[str, Any] | None]:
    """Weighted share of eligible members with official events (hot_group 1.3.0).

    ``share_N`` is the fraction of ``instrument_ids`` (the eligible members)
    with at least one official event in the last N window sessions; the raw
    value is ``0.5×share_1 + 0.3×share_5 + 0.2×share_20`` (#474), which the
    board percentile then normalises (:func:`_catalyst_percentile`).  Counting
    members instead of events keeps one prolific filer, or a large group, from
    saturating it.  With every window session answered, no event is a valid 0;
    with any session unanswered the value is null even when events were
    stored (the coverage, not the events found, decides whether the count is
    complete).  Only events with ``id <= events_through_id`` count, so the
    stored inputs can be recomputed after later collects add events.
    """

    if not instrument_ids or not trading_dates or not coverage["complete"]:
        return None, None
    rows = db.execute(
        select(Event.instrument_id, Event.event_date).where(
            Event.instrument_id.in_(instrument_ids),
            Event.event_date.in_(trading_dates),
            Event.source.in_(CATALYST_EVENT_SOURCES),
            Event.id <= events_through_id,
        )
    ).all()
    date_index = {value: index + 1 for index, value in enumerate(trading_dates)}
    members: dict[int, set[int]] = {
        window: set() for window, _ in CATALYST_WINDOW_WEIGHTS
    }
    for instrument_id, event_date in rows:
        session_no = date_index.get(event_date)
        if session_no is None:
            continue
        for window in members:
            if session_no > len(trading_dates) - window:
                members[window].add(instrument_id)
    eligible = len(set(instrument_ids))
    value = sum(
        weight * len(members[window]) / eligible
        for window, weight in CATALYST_WINDOW_WEIGHTS
    )
    inputs = {
        "eligible": eligible,
        "event_members": {str(window): len(ids) for window, ids in members.items()},
        "events_through_id": events_through_id,
    }
    return value, inputs


def _catalyst_percentile(
    value: float | None, peers: list[float | None]
) -> float | None:
    """Board percentile of the member share; no event stays a valid 0 (#474).

    A board with a single value scores 0.5 when it has events, as the other
    percentile components do, and 0 without events.
    """

    if value is None:
        return None
    if value == 0:
        return 0.0
    return _percentile(value, peers)


def stored_hot_group_version(score: GroupDailyScore) -> str:
    """The hot_group_v1 version that wrote a score row (unmarked rows predate 1.1.0)."""

    version = (score.details_json or {}).get("hot_group_version")
    return version if isinstance(version, str) and version else HOT_GROUP_LEGACY_VERSION


def archive_group_score(db: Session, score: GroupDailyScore, reason: str) -> None:
    """Copy a score row verbatim into the archive before it is changed.

    One copy per (group, date, writing version): the first copy is the
    version's own result, so a later change to the same row is not archived
    again.  The caller's transaction owns the write.
    """

    version = stored_hot_group_version(score)
    exists = db.scalar(
        select(GroupDailyScoreArchive.id).where(
            GroupDailyScoreArchive.group_id == score.group_id,
            GroupDailyScoreArchive.trading_date == score.trading_date,
            GroupDailyScoreArchive.hot_group_version == version,
        )
    )
    if exists is not None:
        return
    db.add(
        GroupDailyScoreArchive(
            score_id=score.id,
            group_id=score.group_id,
            trading_date=score.trading_date,
            relative_return=score.relative_return,
            relative_return_1d=score.relative_return_1d,
            relative_return_5d=score.relative_return_5d,
            relative_return_20d=score.relative_return_20d,
            breadth=score.breadth,
            volume_strength=score.volume_strength,
            institutional_flow=score.institutional_flow,
            catalyst=score.catalyst,
            score=score.score,
            rank=score.rank,
            eligible_members=score.eligible_members,
            data_quality=score.data_quality,
            details_json=copy.deepcopy(score.details_json),
            hot_group_version=version,
            archive_reason=reason,
            archived_at=utcnow(),
        )
    )


def _hot_group_member_metric(
    db: Session,
    instrument: Instrument,
    score_date: date,
    benchmark_returns: dict[int, float | None],
    absent_evidence: Callable[[date], int | None],
) -> dict[str, Any] | None:
    """One member's hot_group_v1 inputs on ``score_date``; None when it is not eligible.

    The pre-score history is read once and also supplies the prior volumes,
    the last five volumes, the score-date bar and the flow and margin
    sessions, which were separate queries of the same rows before #509.
    """

    history, normalized, _score_factor = _normalized_history_for_score_date(
        db, instrument.id, score_date, columns_only=True
    )
    # The longest window (20) compares the newest of 21 usable sessions.
    usable = _price_return_bars(history, score_date, normalized, last=21)
    returns = {
        window: _price_return(history, score_date, window, normalized, usable=usable)
        for window in (1, 5, 20)
    }
    if any(
        returns[window] is None or benchmark_returns[window] is None
        for window in (1, 5, 20)
    ):
        return None
    features = db.scalar(
        select(TechnicalFeature).where(
            TechnicalFeature.instrument_id == instrument.id,
            TechnicalFeature.trading_date == score_date,
        )
    )
    values = features.features_json if features else {}
    # The up-to-20 raw volumes before the score date (``_prior_20_window``);
    # only the newest history bar can be the score date itself.
    prior_volumes = (
        [int(bar.volume) for bar in history[-21:] if bar.trading_date < score_date][
            -20:
        ]
        if features
        else []
    )
    current_volume = _safe_float(values.get("volume", None))
    if current_volume is None:
        bar = (
            history[-1] if history and history[-1].trading_date == score_date else None
        )
        current_volume = float(bar.volume) if bar else None
    if not prior_volumes or current_volume is None or sum(prior_volumes) <= 0:
        return None
    excess = {
        window: float(returns[window]) - float(benchmark_returns[window])
        for window in (1, 5, 20)
    }
    volume_1d = current_volume / (sum(prior_volumes) / len(prior_volumes))
    # The last five bars up to the score date, newest first.
    last_five = [bar.volume for bar in reversed(history[-5:])]
    volume_5d = (
        (sum(last_five) / len(last_five)) / (sum(prior_volumes) / len(prior_volumes))
        if len(last_five) == 5
        else None
    )
    if volume_5d is None:
        return None
    flow_ratio, flow_absent = _hot_group_flow_with_absent_evidence(
        db, instrument.id, score_date, absent_evidence, history=history
    )
    return {
        "instrument_id": instrument.id,
        "exchange": instrument.exchange,
        "symbol": instrument.symbol,
        "instrument_type": instrument.instrument_type,
        "etf_category": instrument.etf_category,
        "excess": excess,
        "relative_weighted": 0.20 * excess[1] + 0.30 * excess[5] + 0.50 * excess[20],
        "breadth": {
            window: 1.0 if excess[window] > 0 else 0.0 for window in (1, 5, 20)
        },
        "volume_raw": 0.50 * volume_1d + 0.50 * volume_5d,
        "hot_group_flow_ratio": flow_ratio,
        "flow_absent_from_official_file": flow_absent,
        "margin_change_ratio": _margin_change_ratio(
            db, instrument.id, score_date, history=history
        ),
    }


def _calculate_group_scores(
    db: Session, score_date: date, *, group_ids: Iterable[str] | None = None
) -> None:
    """Score the active groups of ``score_date`` and rank them per board.

    ``group_ids`` replaces that selection with exactly those ids; daily leaves
    it out and scores every active group.  A rebuild of an old session passes
    the groups that session already has scores for, so it never adds a group
    to history with today's group definitions (#409), and it scores them
    whether or not they are active now: the session's own groups are its
    ranking population, and today's ``active`` flag must not change it (#412).
    """
    benchmark = _benchmark_instrument(db)
    benchmark_returns = (
        _returns_by_window(db, benchmark.id, score_date)
        if benchmark
        else {1: None, 5: None, 20: None}
    )
    benchmark_dates = (
        _benchmark_session_dates(db, benchmark.id, score_date) if benchmark else []
    )
    if group_ids is None:
        query = select(ThemeGroup).where(ThemeGroup.active.is_(True))
    else:
        query = select(ThemeGroup).where(ThemeGroup.id.in_(list(group_ids)))
    groups = db.scalars(query).all()
    computed: list[dict[str, Any]] = []
    file_evidence: dict[date, dict[str, int]] = {}
    # Dated event coverage per catalyst window: read once for the benchmark
    # window (event_coverage_states reads every run's metadata per call).
    catalyst_coverages: dict[tuple[date, ...], dict[str, Any]] = {}
    # Every group of this run counts the same events (#474: recorded in the
    # row so the audit can recompute the catalyst after later collects).
    events_through_id = int(db.scalar(select(func.max(Event.id))) or 0)

    def catalyst_coverage_for(trading_dates: list[date]) -> dict[str, Any]:
        key = tuple(trading_dates)
        if key not in catalyst_coverages:
            states = (
                mops_events.event_coverage_states(db, trading_dates)
                if trading_dates
                else {}
            )
            catalyst_coverages[key] = _catalyst_coverage(states, trading_dates)
        return catalyst_coverages[key]

    def absent_evidence_for(exchange: str) -> Callable[[date], int | None]:
        def evidence(trading_date: date) -> int | None:
            if trading_date not in file_evidence:
                file_evidence[trading_date] = _official_institutional_file_evidence(
                    db, trading_date
                )
            return file_evidence[trading_date].get(exchange)

        return evidence

    # A member's metrics depend only on the instrument and score_date, so a
    # stock in several groups is computed once per call (#509).
    metrics_by_instrument: dict[int, dict[str, Any] | None] = {}

    for group in groups:
        board = _group_board(group)
        if board is None:
            continue
        members = _allowed_group_members(
            group, _effective_memberships(db, group.id, score_date)
        )
        member_metrics: list[dict[str, Any]] = []
        for _membership, instrument in members:
            if instrument.id not in metrics_by_instrument:
                metrics_by_instrument[instrument.id] = _hot_group_member_metric(
                    db,
                    instrument,
                    score_date,
                    benchmark_returns,
                    absent_evidence_for(instrument.exchange),
                )
            metric = metrics_by_instrument[instrument.id]
            if metric is not None:
                # Each group's rows get their own copy of the shared metric.
                member_metrics.append(copy.deepcopy(metric))

        eligible = len(member_metrics)
        instrument_ids = [item["instrument_id"] for item in member_metrics]
        if benchmark_dates:
            trading_dates = benchmark_dates
        elif instrument_ids:
            trading_dates = _effective_trading_dates(
                db, instrument_ids[0], score_date, 20
            )
        else:
            trading_dates = []
        raw_relative = (
            sum(item["relative_weighted"] for item in member_metrics) / eligible
            if eligible
            else None
        )
        relative_1d = (
            sum(item["excess"][1] for item in member_metrics) / eligible
            if eligible
            else None
        )
        relative_5d = (
            sum(item["excess"][5] for item in member_metrics) / eligible
            if eligible
            else None
        )
        relative_20d = (
            sum(item["excess"][20] for item in member_metrics) / eligible
            if eligible
            else None
        )
        breadth = (
            sum(
                0.20 * item["breadth"][1]
                + 0.30 * item["breadth"][5]
                + 0.50 * item["breadth"][20]
                for item in member_metrics
            )
            / eligible
            if eligible
            else None
        )
        volume_raw = (
            median(item["volume_raw"] for item in member_metrics)
            if member_metrics
            else None
        )
        flow_values = [
            item["hot_group_flow_ratio"]
            for item in member_metrics
            if item["hot_group_flow_ratio"] is not None
            and math.isfinite(item["hot_group_flow_ratio"])
        ]
        absent_members = [
            item for item in member_metrics if item["flow_absent_from_official_file"]
        ]
        flow_coverage = {
            "available": len(flow_values),
            # 1.1.0: the base is the eligible members, as for the other four
            # components; every one of them still needs a flow value.  A member
            # without a bar on the score date has no flow either way.
            "eligible": eligible,
            "member_count": len(members),
            "technical_metrics": eligible,
            "ratio": len(flow_values) / eligible if eligible else 0.0,
            "complete": bool(eligible and len(flow_values) == eligible),
            "absent_from_official_file_members": len(absent_members),
            "absent_from_official_file_member_days": sum(
                len(item["flow_absent_from_official_file"]) for item in absent_members
            ),
            "absent_from_official_file_dates": sorted(
                {
                    day["trading_date"]
                    for item in absent_members
                    for day in item["flow_absent_from_official_file"]
                }
            ),
        }
        flow_raw = sum(flow_values) / eligible if flow_coverage["complete"] else None
        catalyst_coverage = catalyst_coverage_for(trading_dates)
        catalyst, catalyst_inputs = _catalyst_value(
            db, instrument_ids, trading_dates, catalyst_coverage, events_through_id
        )
        categories = sorted(
            {item["etf_category"] for item in member_metrics if item["etf_category"]}
        )
        leaderboard = (
            "etf:" + (categories[0] if categories else "unclassified")
            if group.group_type in {"etf", "instrument_theme"}
            or "etf" in group.name.lower()
            else "equity"
        )
        candidate_rows = sorted(
            member_metrics,
            key=lambda item: (item["excess"][20], item["excess"][5], item["symbol"]),
            reverse=True,
        )
        candidates = (
            [
                {key: item[key] for key in ("instrument_id", "exchange", "symbol")}
                for item in candidate_rows[:MAX_GROUP_CANDIDATES]
            ]
            if eligible >= MIN_GROUP_MEMBERS
            else []
        )
        values: dict[str, float | None] = {
            "relative_return": raw_relative,
            "breadth": breadth,
            "volume_strength": volume_raw,
            "institutional_flow": flow_raw,
            "catalyst": catalyst,
        }
        computed.append(
            {
                "group": group,
                "eligible": eligible,
                "member_count": len(members),
                "leaderboard": leaderboard,
                "board": board,
                "raw_values": values,
                "relative_1d": relative_1d,
                "relative_5d": relative_5d,
                "relative_20d": relative_20d,
                "member_metrics": member_metrics,
                "candidates": candidates,
                "flow_coverage": flow_coverage,
                "catalyst_coverage": catalyst_coverage,
                "catalyst_inputs": catalyst_inputs,
            }
        )

    # Percentiles are cross-sectional within the canonical equity/ETF
    # leaderboard and board, never across companies and ETFs or across
    # official industries and themes.
    for item in computed:
        raw = item["raw_values"]
        peers = [
            other
            for other in computed
            if (other["leaderboard"], other["board"])
            == (item["leaderboard"], item["board"])
        ]
        normalized = {
            "relative_return": _percentile(
                raw["relative_return"],
                [other["raw_values"]["relative_return"] for other in peers],
            ),
            "breadth": raw["breadth"],
            "volume_strength": _percentile(
                raw["volume_strength"],
                [other["raw_values"]["volume_strength"] for other in peers],
            ),
            "institutional_flow": _percentile(
                raw["institutional_flow"],
                [other["raw_values"]["institutional_flow"] for other in peers],
            ),
            "catalyst": _catalyst_percentile(
                raw["catalyst"],
                [other["raw_values"]["catalyst"] for other in peers],
            ),
        }
        score_row = db.scalar(
            select(GroupDailyScore).where(
                GroupDailyScore.group_id == item["group"].id,
                GroupDailyScore.trading_date == score_date,
            )
        )
        if not score_row:
            score_row = GroupDailyScore(
                group_id=item["group"].id, trading_date=score_date
            )
            db.add(score_row)
        elif stored_hot_group_version(score_row) != HOT_GROUP_VERSION:
            archive_group_score(db, score_row, f"superseded_by_{HOT_GROUP_VERSION}")
        score_row.relative_return_1d = item["relative_1d"]
        score_row.relative_return_5d = item["relative_5d"]
        score_row.relative_return_20d = item["relative_20d"]
        score_row.relative_return = item["relative_20d"]
        score_row.breadth = normalized["breadth"]
        score_row.volume_strength = normalized["volume_strength"]
        score_row.institutional_flow = normalized["institutional_flow"]
        score_row.catalyst = normalized["catalyst"]
        if item["eligible"] < MIN_GROUP_MEMBERS:
            score_row.score = None
            score_row.rank = None
            score_row.data_quality = "insufficient_members"
        else:
            score_row.score = calculate_group_score(normalized)
            quality = group_score_quality(normalized)
            score_row.data_quality = (
                "partial"
                if not item["flow_coverage"]["complete"] and quality == "complete"
                else quality
            )
            if score_row.score is None:
                score_row.rank = None
        score_row.eligible_members = item["eligible"]
        score_row.details_json = {
            "hot_group_version": HOT_GROUP_VERSION,
            "benchmark": "TAIEX",
            "benchmark_returns": benchmark_returns,
            "member_return_identity_version": "instrument-id-v1",
            "member_returns": [
                {
                    "instrument_id": member["instrument_id"],
                    "exchange": member["exchange"],
                    "symbol": member["symbol"],
                    "excess_return_1d": member["excess"][1],
                    "excess_return_5d": member["excess"][5],
                    "excess_return_20d": member["excess"][20],
                    "volume_strength_raw": member["volume_raw"],
                    # Keep the legacy field for consumers of the group detail
                    # payload, while explicitly recording the hot-group
                    # denominator and formula version so it cannot be confused
                    # with a strategy evaluator's average-daily-volume ratio.
                    "institutional_flow_to_turnover_ratio_5d": member[
                        "hot_group_flow_ratio"
                    ],
                    "hot_group_institutional_flow_to_sum_volume_ratio_5d": member[
                        "hot_group_flow_ratio"
                    ],
                    "institutional_flow_ratio_denominator": "sum_volume_20d",
                    "institutional_flow_formula_version": INSTITUTIONAL_FLOW_FORMULA_VERSION,
                    # Sessions counted as zero net flow because the member was
                    # absent from that day's received official file.
                    "institutional_flow_absent_from_official_file": member[
                        "flow_absent_from_official_file"
                    ],
                    "margin_balance_change_ratio_5d": member["margin_change_ratio"],
                }
                for member in item["member_metrics"]
            ],
            "candidate_identity_version": "instrument-id-v1",
            "candidate_instruments": (
                item["candidates"][:MAX_GROUP_CANDIDATES]
                if score_row.score is not None
                else []
            ),
            "candidate_symbols": (
                [
                    candidate["symbol"]
                    for candidate in item["candidates"][:MAX_GROUP_CANDIDATES]
                ]
                if score_row.score is not None
                else []
            ),
            "minimum_candidate_policy": [MIN_GROUP_CANDIDATES, MAX_GROUP_CANDIDATES],
            "raw_values": raw,
            "normalized_values": normalized,
            "institutional_flow_coverage": item["flow_coverage"],
            "catalyst_coverage": item["catalyst_coverage"],
            "catalyst_inputs": item["catalyst_inputs"],
            "leaderboard": item["leaderboard"],
            "board": item["board"],
            "member_count": item["member_count"],
            "weights": GROUP_SCORE_WEIGHTS,
            "methodology": HOT_GROUP_CONFIG["components"],
        }
        item["score_row"] = score_row

    for item in computed:
        if item.get("score_row") is None or item["score_row"].score is None:
            continue
        peers = [
            other["score_row"]
            for other in computed
            if (other["leaderboard"], other["board"])
            == (item["leaderboard"], item["board"])
            and other.get("score_row") is not None
            and other["score_row"].score is not None
        ]
        for rank, row in enumerate(
            sorted(peers, key=lambda value: value.score, reverse=True), start=1
        ):
            row.rank = rank


class StrategyVersionError(RuntimeError):
    """A named refusal to reuse or overwrite stored strategy history.

    ``code`` is what an analysis attempt surfaces as its failure detail.
    """

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code


def _exact_json(left: Any, right: Any) -> bool:
    """JSON identity that keeps bool, int and float apart (``False != 0.0``)."""

    return json.dumps(left, sort_keys=True, separators=(",", ":")) == json.dumps(
        right, sort_keys=True, separators=(",", ":")
    )


def _ensure_strategies(
    db: Session, registry: Mapping[str, Strategy] | None = None
) -> dict[str, StrategyVersion]:
    """Return the canonical row for each strategy under the current formula.

    A row is identified by (name, version, formula_version); rows stored under
    another formula, or unclassified by the 0009 migration, are never reused or
    modified, so signals written under them keep their original configuration.
    ``registry`` replaces REGISTRY only for a research backtest
    (``app.strategies.ablation``).
    """

    snapshots = canonical_config_snapshot(registry)
    versions: dict[str, StrategyVersion] = {}
    for key, config in canonical_configs(registry).items():
        snapshot = snapshots[key]
        strategy = db.scalar(
            select(StrategyVersion).where(
                StrategyVersion.name == config["name"],
                StrategyVersion.version == config["version"],
                StrategyVersion.formula_version == INSTITUTIONAL_FLOW_FORMULA_VERSION,
            )
        )
        if not strategy:
            strategy = StrategyVersion(
                name=config["name"],
                version=config["version"],
                formula_version=INSTITUTIONAL_FLOW_FORMULA_VERSION,
                kind=config["kind"],
                config_json=snapshot,
                canonical_config_snapshot=snapshot,
            )
            db.add(strategy)
        elif not (
            strategy.kind == config["kind"]
            and _exact_json(strategy.config_json, snapshot)
            and _exact_json(strategy.canonical_config_snapshot, snapshot)
        ):
            raise StrategyVersionError(
                "strategy_snapshot_mismatch",
                f"{config['name']} {config['version']} {INSTITUTIONAL_FLOW_FORMULA_VERSION} "
                f"(id {strategy.id}) differs from the canonical configuration",
            )
        versions[key] = strategy
    db.flush()
    return versions


def _require_same_formula(
    db: Session, signal: Signal, strategy: StrategyVersion
) -> None:
    """Refuse to rewrite a stored signal that belongs to another formula.

    The analysis ``signal_key`` carries name and version but not the formula, so
    a rerun of a date stored under an older formula would otherwise overwrite
    that result and repoint it at the current row.
    """

    if signal.strategy_version_id == strategy.id:
        return
    stored = (
        db.get(StrategyVersion, signal.strategy_version_id)
        if signal.strategy_version_id
        else None
    )
    raise StrategyVersionError(
        "signal_formula_conflict",
        f"signal {signal.signal_key} (id {signal.id}) is stored under formula "
        f"{stored.formula_version if stored else 'unattributed'}, not {strategy.formula_version}",
    )


def _next_execution_date(db: Session, signal_date: date) -> NextSession:
    """The market's next session after the signal day (#294).

    Read from the stored official schedule only (app.trading_calendar), never
    from later bars, so the night of the signal and any later replay agree.
    No date (and the reason) when the schedule cannot answer.
    """

    return next_session(db, signal_date)


def _best_group_for_signal(
    db: Session, instrument_id: int, signal_date: date
) -> GroupDailyScore | None:
    """Return a usable as-of group return for an individual strategy.

    ``hot_group_v1`` may be unranked when one of its discovery components
    (for example eligible-member institutional coverage or catalyst events)
    is incomplete.  Breakout/pullback only require the verified group excess
    return, so the product ranking gate must not turn those unrelated
    components into strategy input failures.  Keep the membership, active
    group, TAIEX provenance, minimum-member, and finite-return gates here;
    the product ``/themes`` and action qualification gates remain stricter.
    """
    rows = (
        db.execute(
            select(GroupDailyScore)
            .join(GroupMembership, GroupMembership.group_id == GroupDailyScore.group_id)
            .join(ThemeGroup, ThemeGroup.id == GroupDailyScore.group_id)
            .where(
                GroupMembership.instrument_id == instrument_id,
                GroupMembership.valid_from <= signal_date,
                (
                    GroupMembership.valid_to.is_(None)
                    | (GroupMembership.valid_to >= signal_date)
                ),
                ThemeGroup.active.is_(True),
                # Strategy group confirmation keeps its pre-theme input; themes
                # are ranked research context only.
                ThemeGroup.group_type != THEME_GROUP_TYPE,
                GroupDailyScore.trading_date == signal_date,
                GroupDailyScore.relative_return_20d.is_not(None),
                GroupDailyScore.eligible_members >= MIN_GROUP_MEMBERS,
            )
            .order_by(
                desc(GroupDailyScore.score), desc(GroupDailyScore.relative_return_20d)
            )
        )
        .scalars()
        .all()
    )
    for row in rows:
        details = row.details_json or {}
        if details.get("benchmark") != "TAIEX":
            continue
        if _safe_float(row.relative_return_20d) is None:
            continue
        return row
    return None


def _resolve_group_member_return(
    group_score: GroupDailyScore | None,
    instrument: Instrument,
    signal_date: date,
) -> tuple[int | float | None, dict[str, Any]]:
    """Resolve versioned member evidence without guessing an exchange identity."""
    requested = {
        "instrument_id": instrument.id,
        "exchange": instrument.exchange,
        "symbol": instrument.symbol,
    }
    audit = {
        "version": "group-member-return-lookup/v1",
        "member_return_identity_version": None,
        "group_id": group_score.group_id if group_score else None,
        "group_score_date": group_score.trading_date.isoformat()
        if group_score
        else None,
        "requested": requested,
        "matched": None,
        "mode": "rejected",
        "reason": None,
    }

    def finish(reason: str, value: int | float | None = None):
        audit["reason"] = reason
        if value is None:
            audit["mode"] = "rejected"
        if value is not None:
            audit["matched"] = dict(requested)
        return value, audit

    if group_score is None:
        return finish("group_missing")
    if group_score.trading_date != signal_date:
        return finish("score_date_mismatch")
    details = group_score.details_json
    if not isinstance(details, dict):
        return finish("invalid_details")
    marker = details.get("member_return_identity_version")
    audit["member_return_identity_version"] = marker
    rows = details.get("member_returns")
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        return finish("invalid_member_returns")
    # A score without the marker carries symbol text only; that cannot prove
    # which exchange's instrument the return belongs to.
    if marker != "instrument-id-v1":
        return finish("unsupported_identity_version")
    audit["mode"] = "instrument_id"
    ids, pairs = set(), set()
    for row in rows:
        row_id, exchange, symbol = (
            row.get("instrument_id"),
            row.get("exchange"),
            row.get("symbol"),
        )
        if (
            type(row_id) is not int
            or row_id <= 0
            or type(exchange) is not str
            or not exchange
            or type(symbol) is not str
            or not symbol
        ):
            return finish("invalid_member_identity")
        if row_id in ids or (exchange, symbol) in pairs:
            return finish("duplicate_member_identity")
        ids.add(row_id)
        pairs.add((exchange, symbol))
    matches = [row for row in rows if row["instrument_id"] == instrument.id]
    if not matches:
        return finish("member_not_found")
    member = matches[0]
    if (
        member["exchange"] != instrument.exchange
        or member["symbol"] != instrument.symbol
    ):
        return finish("member_identity_conflict")
    value = member.get("excess_return_20d")
    if type(value) not in (int, float):
        return finish("invalid_member_return")
    try:
        if not math.isfinite(value):
            return finish("invalid_member_return")
    except OverflowError:
        return finish("invalid_member_return")
    return finish("matched", value)


def _set_signal_status(signal: Signal, next_status: str) -> None:
    if signal.status == next_status:
        return
    # A later retry may fill data that was previously incomplete.  Follow the
    # declared lifecycle through observation before promoting it to a new
    # actionable state; never bypass the domain transition contract.
    if (
        signal.status in {"data_incomplete", "invalid_levels"}
        and next_status == "conditional"
    ):
        signal.status = "observation"
    # Tracking may discover an outcome on the first executable session.  The
    # canonical lifecycle still requires conditional -> active before moving
    # to target/invalid/incomparable, so explicitly walk those intermediate
    # states instead of bypassing the domain contract.
    if next_status in {
        "active",
        "target_1_hit",
        "target_2_hit",
        "invalidated",
        "incomparable",
    }:
        if signal.status in {"data_incomplete", "invalid_levels"}:
            signal.status = "observation"
        if signal.status == "observation":
            signal.status = "conditional"
        if signal.status == "conditional" and next_status != "active":
            signal.status = "active"
    result = validate_signal_status_transition(signal.status, next_status)
    if result.valid:
        signal.status = next_status


@dataclass(frozen=True)
class _SignalContext:
    """One instrument's session: the shared strategy inputs and their audit."""

    bar: MarketBar
    inputs: StrategyInputs
    eligible: bool
    eligibility_reason: str | None
    group_score: GroupDailyScore | None
    group_member_return_lookup: dict[str, Any]
    input_provenance: Any


def _signal_context(
    db: Session,
    *,
    instrument: Instrument,
    signal_date: date,
    capture: Any = None,
) -> _SignalContext | None:
    """Build the strategy inputs once; None when the session has no bar."""

    bar = db.scalar(
        select(MarketBar).where(
            MarketBar.instrument_id == instrument.id,
            MarketBar.trading_date == signal_date,
        )
    )
    if not bar:
        return None
    feature = db.scalar(
        select(TechnicalFeature).where(
            TechnicalFeature.instrument_id == instrument.id,
            TechnicalFeature.trading_date == signal_date,
        )
    )
    values = feature.features_json if feature else {}
    raw_bar_count = values.get("bar_count_60d", values.get("bar_count", 0))
    try:
        bar_count = int(raw_bar_count)
    except (TypeError, ValueError):
        bar_count = 0
    eligible, eligibility_reason = instrument_eligibility(
        instrument.instrument_type,
        bar_count,
        instrument.etf_category,
    )
    group_score = _best_group_for_signal(db, instrument.id, signal_date)
    group_excess, group_member_return_lookup = _resolve_group_member_return(
        group_score, instrument, signal_date
    )
    strategy_flow_ratio = _strategy_institutional_flow_to_average_volume_ratio(
        db,
        instrument.id,
        signal_date,
    )
    margin_ratio = _margin_change_ratio(db, instrument.id, signal_date)
    margin_financing = _margin_financing(db, instrument, signal_date, margin_ratio)
    margin_base = _margin_zero_base(db, instrument.id, signal_date, margin_ratio)
    prior_window = _prior_20_window(db, instrument.id, signal_date) if feature else {}
    inputs = StrategyInputs(
        bar_count=bar_count,
        close=_safe_float(bar.close),
        volume=_safe_float(bar.volume),
        ma20=_safe_float(values.get("ma20")),
        ma60=_safe_float(values.get("ma60")),
        atr14=_safe_float(values.get("atr14")),
        prior_highs=prior_window.get("highs"),
        prior_volumes=prior_window.get("volumes"),
        group_excess_return_20d=group_excess,
        institutional_flow_ratio_5d=strategy_flow_ratio,
        margin_change_ratio_5d=margin_ratio,
        margin_financing=margin_financing,
        margin_zero_base=margin_base,
    )
    input_provenance = None
    capture_mode = (
        getattr(capture, "input_provenance", None) if capture is not None else None
    )
    if capture_mode in ("selected-bar/v1", "selected-bar-prior-volumes/v1"):
        selected_bar = capture.selected_bar_provenance(
            db,
            bar=bar,
            instrument=instrument,
            signal_date=signal_date,
            close=inputs.close,
            volume=inputs.volume,
        )
        input_provenance = selected_bar
        if capture_mode == "selected-bar-prior-volumes/v1":
            prior_input = capture.prior_volumes_provenance(
                db,
                instrument=instrument,
                feature=feature,
                signal_date=signal_date,
                arguments=asdict(inputs),
            )
            input_provenance = {
                "selected_bar": selected_bar,
                "prior_volumes": prior_input,
            }
    return _SignalContext(
        bar=bar,
        inputs=inputs,
        eligible=eligible,
        eligibility_reason=eligibility_reason,
        group_score=group_score,
        group_member_return_lookup=group_member_return_lookup,
        input_provenance=input_provenance,
    )


def _evaluate_strategies(
    context: _SignalContext,
    capture: Any = None,
    registry: Mapping[str, Strategy] | None = None,
) -> dict[str, RuleEvaluation]:
    """Every registered strategy's rule on the shared inputs, in REGISTRY order."""

    evaluations: dict[str, RuleEvaluation] = {}
    for key, strategy in (REGISTRY if registry is None else registry).items():
        arguments = strategy.arguments(context.inputs)
        if capture is not None:
            if context.input_provenance is None:
                capture.before(key, arguments)
            else:
                capture.before(
                    key, arguments, input_provenance=context.input_provenance
                )
        evaluations[key] = strategy.rule(**arguments)
        if capture is not None:
            capture.after(key, evaluations[key])
    return evaluations


def _write_strategy_signal(
    db: Session,
    *,
    instrument: Instrument,
    signal_date: date,
    strategies: dict[str, StrategyVersion],
    strategy_key: str,
    context: _SignalContext,
    evaluations: dict[str, RuleEvaluation],
    namespace: str = "analysis",
    capture: Any = None,
    registry: Mapping[str, Strategy] | None = None,
) -> None:
    registry = REGISTRY if registry is None else registry
    rule = registry[strategy_key]
    inputs = context.inputs
    group_score = context.group_score
    selected = evaluations[strategy_key]
    levels = (
        rule.actionable_levels(inputs)
        if selected.passed and inputs.close is not None
        else SignalLevels()
    )
    entry_type = rule.entry_type
    validation = validate_signal_levels(
        entry_type=entry_type,
        reference_entry=levels.reference_entry,
        breakout_price=levels.breakout_price,
        invalid_price=levels.invalid_price,
        target_1=levels.target_1,
        target_2=levels.target_2,
    )
    missing_reasons = (
        list(dict.fromkeys(selected.reasons))
        if selected.state == "data_incomplete"
        else []
    )
    if not context.eligible and context.eligibility_reason:
        missing_reasons.insert(0, context.eligibility_reason)
    if group_score is None:
        missing_reasons.append("effective_group_score_missing_or_under_minimum_members")
    if context.bar.is_suspended:
        missing_reasons.append("signal_day_suspended")

    if not validation.valid and selected.passed:
        status = "invalid_levels"
    elif selected.passed and context.eligible and not missing_reasons:
        status = "conditional"
    elif missing_reasons or selected.state == "data_incomplete":
        status = "data_incomplete"
    else:
        status = "observation"
    # An observation with no actionable setup is still a valid contract output;
    # it must not receive fabricated price levels or a confidence score.
    if status == "observation":
        levels = SignalLevels()

    strategy = strategies[strategy_key]
    signal_key = (
        f"{namespace}-{instrument.exchange}-{instrument.symbol}-"
        f"{signal_date.isoformat()}-{strategy.name}-{strategy.version}"
    )
    signal = db.scalar(select(Signal).where(Signal.signal_key == signal_key))
    if signal:
        _require_same_formula(db, signal, strategy)
    existing_confidence = signal.confidence if signal else None
    existing_evidence = (
        dict(signal.rule_evidence_json)
        if signal and isinstance(signal.rule_evidence_json, dict)
        else {}
    )
    if not signal:
        # SQLAlchemy applies mapped-column defaults at INSERT time.  Set the
        # lifecycle's initial state explicitly so the domain transition from
        # observation to conditional is evaluated for a brand-new signal too.
        signal = Signal(
            signal_key=signal_key,
            signal_date=signal_date,
            instrument_id=instrument.id,
            status="observation",
        )
        db.add(signal)
    _set_signal_status(signal, status)
    signal.signal_date = signal_date
    signal.instrument_id = instrument.id
    signal.strategy_version_id = strategy.id
    signal.entry_type = entry_type
    signal.reference_entry = levels.reference_entry
    signal.pullback_low = levels.pullback_low
    signal.pullback_high = levels.pullback_high
    signal.breakout_price = levels.breakout_price
    signal.invalid_price = levels.invalid_price
    signal.target_1 = levels.target_1
    signal.target_2 = levels.target_2
    # New rows deliberately leave the nullable legacy field empty.  If a
    # same-key historical row already has a numeric value, keep it intact so a
    # rerun cannot rewrite v1's stored result; the evidence marker makes its
    # non-calibrated meaning explicit to readers.
    if existing_confidence is None:
        signal.confidence = None
        confidence_semantics = dict(SIGNAL_CONFIDENCE_SEMANTICS)
    else:
        signal.confidence = existing_confidence
        confidence_semantics = signal_confidence_semantics(
            existing_confidence,
            existing_evidence,
            strategy_name=strategy.name,
            strategy_version=strategy.version,
        )
    # Every row records every registered strategy's state, keyed by its kind.
    states = {registry[key].kind: evaluation for key, evaluation in evaluations.items()}
    signal.rationale = "; ".join(
        [
            *(
                f"{kind}={evaluation.state}:{','.join(evaluation.reasons)}"
                for kind, evaluation in states.items()
            ),
            f"group={group_score.group_id if group_score else 'missing'}",
            f"missing={','.join(missing_reasons)}"
            if missing_reasons
            else "required inputs complete",
        ]
    )
    signal.data_cutoff = f"{signal_date.isoformat()} 13:30 Asia/Taipei"
    signal.source_report = context.bar.source
    execution = _next_execution_date(db, signal_date)
    signal.earliest_execution_date = execution.date
    signal.data_quality = (
        "complete"
        if status in {"conditional", "observation"} and not missing_reasons
        else "incomplete"
    )
    signal.rule_evidence_json = {
        # Preserve legacy/audit-only keys while refreshing the canonical fields
        # below for the current evaluation.
        **existing_evidence,
        "strategy": strategy_key,
        "strategy_version": strategy.version,
        "group_member_return_lookup": context.group_member_return_lookup,
        "confidence_semantics": confidence_semantics,
        "actionable": status == "conditional",
        **{
            kind: {"state": evaluation.state, "reasons": evaluation.reasons}
            for kind, evaluation in states.items()
        },
        "inputs": {
            "prior_20_highs": inputs.prior_highs,
            "prior_20_volumes": inputs.prior_volumes,
            "group_excess_return_20d": inputs.group_excess_return_20d,
            # The strategy contract normalizes five-day institutional flow
            # (shares) by average daily volume (shares) across the twenty
            # sessions ending on the signal day.  This is intentionally
            # different from hot_group_v1's sum-volume denominator, and the
            # denominator and formula version are persisted with the evidence.
            "institutional_flow_to_turnover_ratio_5d": inputs.institutional_flow_ratio_5d,
            "strategy_institutional_flow_to_average_volume_ratio_5d": inputs.institutional_flow_ratio_5d,
            "institutional_flow_ratio_denominator": "average_daily_volume_20d",
            "institutional_flow_formula_version": INSTITUTIONAL_FLOW_FORMULA_VERSION,
            "margin_balance_change_ratio_5d": inputs.margin_change_ratio_5d,
            # app.margin_lists state (Issue #392); the lists it read are
            # margin_lists rows of the ratio's sessions.
            "margin_eligibility": inputs.margin_financing,
            # app.margin_zero_base state (Issue #404): the ratio's base was
            # 0; null when the ratio is defined or its data is missing.
            "margin_zero_base": inputs.margin_zero_base,
            "bar_count_60d": inputs.bar_count,
            "ma20": inputs.ma20,
            "ma60": inputs.ma60,
        },
        "risk_validation": {"valid": validation.valid, "errors": validation.errors},
        "execution": {
            "signal_time": "T_close",
            "earliest": signal.earliest_execution_date.isoformat()
            if signal.earliest_execution_date
            else None,
            "calendar": execution.evidence(),
            "fill_policy": "next_session_open_or_better_plus_adverse_slippage",
            "execution_slippage_bps": EXECUTION_SLIPPAGE_BPS,
            "round_trip_transaction_cost_bps": ROUND_TRIP_TRANSACTION_COST_BPS,
            "return_measure": "adjusted_close_divided_by_filled_entry_minus_one_minus_round_trip_cost",
        },
    }
    if capture is not None:
        capture.persist(
            db,
            signal=signal,
            instrument=instrument,
            strategy=strategy,
            strategy_key=strategy_key,
            namespace=namespace,
        )


def _upsert_signal_for_strategy(
    db: Session,
    *,
    instrument: Instrument,
    signal_date: date,
    strategies: dict[str, StrategyVersion],
    strategy_key: str,
    namespace: str = "analysis",
    capture: Any = None,
) -> bool:
    """Write one strategy's row; every strategy is evaluated for the rationale."""

    context = _signal_context(
        db, instrument=instrument, signal_date=signal_date, capture=capture
    )
    if context is None:
        return False
    _write_strategy_signal(
        db,
        instrument=instrument,
        signal_date=signal_date,
        strategies=strategies,
        strategy_key=strategy_key,
        context=context,
        evaluations=_evaluate_strategies(context, capture),
        namespace=namespace,
        capture=capture,
    )
    return True


def _upsert_signal(
    db: Session,
    *,
    instrument: Instrument,
    signal_date: date,
    strategies: dict[str, StrategyVersion],
    namespace: str = "analysis",
    capture: Any = None,
    registry: Mapping[str, Strategy] | None = None,
) -> bool:
    """Persist one auditable result per registered strategy and session.

    The inputs are built and every strategy evaluated once per instrument;
    each strategy's row then records all of their states.
    """

    context = _signal_context(
        db, instrument=instrument, signal_date=signal_date, capture=capture
    )
    if context is None:
        return False
    evaluations = _evaluate_strategies(context, capture, registry)
    for strategy_key in REGISTRY if registry is None else registry:
        _write_strategy_signal(
            db,
            instrument=instrument,
            signal_date=signal_date,
            strategies=strategies,
            strategy_key=strategy_key,
            context=context,
            evaluations=evaluations,
            namespace=namespace,
            capture=capture,
            registry=registry,
        )
    return True


def _generate_signals(
    db: Session,
    signal_date: date,
    strategies: dict[str, StrategyVersion],
    *,
    namespace: str = "analysis",
    capture: Any = None,
    registry: Mapping[str, Strategy] | None = None,
) -> int:
    instruments = db.scalars(
        select(Instrument).where(
            Instrument.instrument_type.in_({"stock", "etf", "ipo"}),
            Instrument.status == "active",
        )
    ).all()
    count = 0
    for instrument in instruments:
        count += int(
            _upsert_signal(
                db,
                instrument=instrument,
                signal_date=signal_date,
                strategies=strategies,
                namespace=namespace,
                capture=capture,
                registry=registry,
            )
        )
    return count


def _upsert_raw_payload(
    db: Session, run: IngestionRun, payload: FetchedPayload
) -> RawPayload:
    # SQLAlchemy's timestamp default must not turn missing capture evidence
    # into an apparently valid observation time.
    if not isinstance(payload.collected_at, datetime):
        raise OfficialDataError("raw capture timestamp is missing or invalid")
    row = db.scalar(
        select(RawPayload).where(
            RawPayload.ingestion_run_id == run.id,
            RawPayload.source == payload.source,
            RawPayload.endpoint == payload.endpoint,
            RawPayload.sha256 == payload.sha256,
        )
    )
    if row:
        _restore_cited_raw_file(row, payload)
        return row
    row = RawPayload(
        ingestion_run_id=run.id,
        source=payload.source,
        endpoint=payload.endpoint,
        payload_path=str(payload.payload_path),
        sha256=payload.sha256,
        data_as_of=payload.data_as_of,
        collected_at=(
            payload.collected_at.astimezone(timezone.utc).replace(tzinfo=None)
            if payload.collected_at.tzinfo is not None
            else payload.collected_at
        ),
    )
    db.add(row)
    db.flush()
    return row


def _restore_cited_raw_file(row: RawPayload, payload: FetchedPayload) -> None:
    """Write the capture back to the file ROW cites when that file is not whole (#772).

    Raw files sit under the day they were captured, so a refetch of the same content
    lands in today's directory while ROW, and every row citing it, keeps the old path.
    A missing, empty or damaged old file gets this capture's bytes (the same sha256);
    the database is not changed.  A failed write raises, so the run is not a success.
    Only the row found here, of the same run, is restored (decision 6893166947): an
    empty file a row of another run cites stays as it is.
    """

    if not row.payload_path or not row.sha256:
        return
    target = payload_file(row.payload_path)
    fetched = payload_file(str(payload.payload_path))
    if target == fetched:
        return  # persist_raw_payload has just made this file whole
    if raw_file_state(target, row.sha256) is None:
        return
    collected = row.collected_at
    state = ensure_raw_file(
        target,
        read_raw_file(fetched),
        {
            "source": row.source,
            "endpoint": row.endpoint,
            "sha256": row.sha256,
            "data_as_of": row.data_as_of,
            "collected_at": collected.isoformat() if collected else None,
        },
    )
    if state is not None:
        warn_raw(
            f"raw payload {row.id} file {target} was {state}; restored it from {fetched}"
        )


def lists_are_current(score_date: date, today: date | None = None) -> bool:
    """Whether today's official lists describe the collected session (Issue #838).

    The daily collect asks for today's session (or, on a weekend, the last
    weekday's), which is the session the lists describe.  Any older session is
    a backfill or a re-run, for which they only say what is listed today.
    ``collect`` passes the Taipei date it started on, so a run that reaches
    the upsert after midnight still counts as that day's.
    """

    return score_date >= latest_weekday(today or taipei_today())


def left_the_lists(
    record: InstrumentRecord, newlisting_digests: set[str], today: date
) -> bool:
    """A ``company/newlisting`` row of a company no longer in the master (#838 review).

    For an old session ``twse_universe_records`` keeps such a row as an
    ``ipo`` record because it is recent against that session; against today
    it is not, so the company has left the master since (delisted or moved).
    """

    return record.payload_sha256 in newlisting_digests and not _is_recent_listing(
        today, record.listing_date
    )


def _create_left_instrument(
    db: Session, record: InstrumentRecord, observed: date
) -> Instrument:
    """A new instrument of a code that left the lists: transferred or delisted.

    The status is ``create_history_instrument``'s rule, with one
    ``instrument_status`` row as its evidence; the daily status sync, which
    would otherwise close it, never runs for an old session.
    """

    moved = stored_instrument(db, OTHER_EXCHANGE[record.exchange], record.symbol)
    status = "transferred" if moved is not None else "delisted"
    instrument = Instrument(
        market="TW",
        exchange=record.exchange,
        symbol=record.symbol,
        name=record.name or record.symbol,
        instrument_type=record.instrument_type,
        etf_category=record.etf_category,
        industry=record.industry,
        listing_date=record.listing_date,
        is_watchlisted=False,
        status=status,
    )
    db.add(instrument)
    db.flush()
    _upsert_quality(
        db,
        "instrument_status",
        f"{record.exchange}:{record.symbol}",
        observed,
        status,
        [],
        {
            "exchange": record.exchange,
            "symbol": record.symbol,
            "instrument_type": record.instrument_type,
            "status": status,
            "listing_date": record.listing_date.isoformat()
            if record.listing_date
            else None,
            "previous_status": None,
            "created_from": "company/newlisting row of an old-session collect",
            "reason": "listed_on_other_exchange"
            if moved is not None
            else "absent_from_official_lists",
        },
        source=record.exchange.lower(),
    )
    return instrument


def _upsert_official_instrument(
    db: Session,
    record: InstrumentRecord,
    *,
    current: bool = True,
    left_lists: bool = False,
    observed: date | None = None,
) -> Instrument:
    if left_lists and observed is not None:
        stored = stored_instrument(db, record.exchange, record.symbol)
        if stored is None:
            return _create_left_instrument(db, record, observed)
    return get_or_create_instrument(
        db,
        record.symbol,
        record.name,
        record.instrument_type,
        record.etf_category,
        record.listing_date,
        exchange=record.exchange,
        industry=record.industry,
        source="official",
        current=current,
    )


# Stored official observations are not rewritten by a routine re-run.  A
# new row takes every value; an existing row only gains values for fields that
# are still empty, and a differing non-empty value is kept and reported as a
# conflict.  ``overwrite`` (collect force=True) replaces stored values for an
# explicit, deliberate refetch, but an empty incoming value never clears one.
# A fill keeps the row's provenance (raw_payload_id, source, data_as_of,
# collected_at), which still describes the values already stored; the filled
# fields and the new capture are recorded as a value fill on the collect run.
# The one exception is institutional flow (Issue #387): the exchanges revise it
# after the first publication, so a later capture of the same official file
# replaces differing stored values (see _upsert_official_chip).
# A chip row keeps one provenance per value group (Issue #395): a group the
# row did not have yet (margin published after the institutional file) takes
# the filling capture as its provenance instead of recording a fill.
MAX_RECORDED_VALUE_CONFLICTS = 50
INSTITUTIONAL_FIELDS = ("foreign_buy", "trust_buy", "dealer_buy")


def _apply_official_values(
    row: Any,
    values: dict[str, Any],
    *,
    is_new: bool,
    overwrite: bool,
    conflicts: list[dict[str, Any]] | None,
    label: str,
    revisable: Iterable[str] = (),
    revised: dict[str, dict[str, Any]] | None = None,
) -> list[str]:
    """Apply the values and return the names of the fields that changed.

    A differing non-empty value of a field in ``revisable`` replaces the stored
    one; the stored and incoming values go to ``revised`` instead of
    ``conflicts``.
    """

    revisable = set(revisable)
    changed: list[str] = []
    for field_name, value in values.items():
        current = getattr(row, field_name)
        if is_new:
            setattr(row, field_name, value)
            changed.append(field_name)
        elif value is None or current == value:
            continue
        elif overwrite or current is None:
            setattr(row, field_name, value)
            changed.append(field_name)
        elif field_name in revisable:
            setattr(row, field_name, value)
            changed.append(field_name)
            if revised is not None:
                revised[field_name] = {"stored": current, "incoming": value}
        elif conflicts is not None:
            conflicts.append(
                {
                    "row": label,
                    "field": field_name,
                    "stored": current,
                    "incoming": value,
                }
            )
    return changed


def _set_official_provenance(
    row: Any,
    *,
    changed: list[str],
    replace: bool,
    source: str,
    data_as_of: datetime | None,
    raw_payload_id: int | None,
    fills: list[dict[str, Any]] | None,
    fill_key: dict[str, Any],
) -> None:
    """Point a new or overwritten row at this capture; record a fill otherwise."""

    if not changed:
        return
    if replace:
        row.source = source
        row.data_as_of = data_as_of
        row.collected_at = utcnow()
        row.raw_payload_id = raw_payload_id
    elif fills is not None:
        fills.append(
            {**fill_key, "fields": sorted(changed), "raw_payload_id": raw_payload_id}
        )


def _apply_official_turnover(
    bar: MarketBar,
    record: BarRecord,
    *,
    is_new: bool,
    overwrite: bool,
    conflicts: list[dict[str, Any]] | None,
    label: str,
) -> bool:
    """Treat turnover, its status and its reason as one observation.

    A stored amount is "empty" when its status is not ``available``; only an
    incoming ``available`` amount can fill it, and all three fields change
    together so the status never contradicts the amount.
    """

    incoming = (record.turnover, record.turnover_status, record.turnover_reason)
    stored = (bar.turnover, bar.turnover_status, bar.turnover_reason)
    if not is_new:
        if record.turnover_status != "available" or stored == incoming:
            return False
        if bar.turnover_status == "available" and not overwrite:
            if conflicts is not None:
                conflicts.append(
                    {
                        "row": label,
                        "field": "turnover",
                        "stored": list(stored),
                        "incoming": list(incoming),
                    }
                )
            return False
    bar.turnover, bar.turnover_status, bar.turnover_reason = incoming
    return True


def _upsert_official_bar(
    db: Session,
    instrument: Instrument,
    record: BarRecord,
    raw_payload_id: int | None,
    *,
    overwrite: bool = True,
    conflicts: list[dict[str, Any]] | None = None,
    fills: list[dict[str, Any]] | None = None,
) -> MarketBar:
    bar = db.scalar(
        select(MarketBar).where(
            MarketBar.instrument_id == instrument.id,
            MarketBar.trading_date == record.trading_date,
        )
    )
    is_new = bar is None
    label = f"market_bars:{instrument.exchange}:{instrument.symbol}:{record.trading_date.isoformat()}"
    if (
        not is_new
        and bar.source in INDEX_BAR_SOURCES
        and is_synthetic_bar(record.source, record.turnover_reason)
    ):
        # A real index bar (worker.index_bars, Issue #552) is never put back to
        # the close-only MI_INDEX values, even with --force; a differing close
        # is a conflict.
        if conflicts is not None and round(bar.close, 2) != round(record.close, 2):
            conflicts.append(
                {
                    "row": label,
                    "field": "close",
                    "stored": bar.close,
                    "incoming": record.close,
                }
            )
        return bar
    if is_new:
        bar = MarketBar(instrument_id=instrument.id, trading_date=record.trading_date)
        db.add(bar)
    changed = _apply_official_values(
        bar,
        {
            "open": record.open,
            "high": record.high,
            "low": record.low,
            "close": record.close,
            "adj_close": record.adj_close or record.close,
            "volume": record.volume,
            "is_suspended": record.is_suspended,
            # The official trade count (Issue #1094) follows the bar's rule:
            # an empty incoming value leaves it, a stored null is filled.
            "trade_count": record.trade_count,
        },
        is_new=is_new,
        overwrite=overwrite,
        conflicts=conflicts,
        label=label,
    )
    if (
        _apply_official_turnover(
            bar,
            record,
            is_new=is_new,
            overwrite=overwrite,
            conflicts=conflicts,
            label=label,
        )
        and "turnover" not in changed
    ):
        changed.append("turnover")
    _set_official_provenance(
        bar,
        changed=changed,
        replace=is_new or overwrite,
        source=record.source,
        data_as_of=_as_datetime(record.data_as_of, record.trading_date),
        raw_payload_id=raw_payload_id,
        fills=fills,
        fill_key={
            "table": "market_bars",
            "exchange": instrument.exchange,
            "symbol": instrument.symbol,
            "trading_date": record.trading_date.isoformat(),
        },
    )
    return bar


def _is_later_institutional_capture(
    db: Session,
    stored: GroupProvenance | None,
    incoming_source: str,
    exchange: str,
    raw_payload_id: int | None,
) -> bool:
    """Whether this capture is a later capture of the stored row's institutional file.

    Both must come from the exchange's official institutional file, and the
    incoming raw capture must be strictly later than the stored institutional
    group's raw capture.  A stored group without a raw capture is dated by its
    ``collected_at``, which is never earlier than its capture.  Without an
    incoming capture nothing is later.
    """

    official = OFFICIAL_INSTITUTIONAL_CHIP_SOURCES.get(exchange)
    if official is None or raw_payload_id is None:
        return False
    if incoming_source != official:
        return False
    if stored is None or stored.source != official:
        return False
    incoming = db.get(RawPayload, raw_payload_id)
    if incoming is None or incoming.collected_at is None:
        return False
    stored_raw = (
        db.get(RawPayload, stored.raw_payload_id)
        if stored.raw_payload_id is not None
        else None
    )
    stored_at = (
        stored_raw.collected_at if stored_raw is not None else stored.collected_at
    )
    return stored_at is not None and incoming.collected_at > stored_at


def _chip_record_groups(record: Any) -> dict[str, tuple[str, str | None]]:
    """The record's value groups: ``{group: (source, data_as_of)}`` (Issue #395).

    The margin group is the record's ``margin_*`` capture.  The institutional
    group is the record's first file unless that is its margin file.  A record
    built without ``margin_*`` (fixtures, older callers) gives its margin values
    the ``+`` part that names a margin file, else its own source.
    """

    parts = [part for part in (record.source or "").split("+") if part] or [
        record.source or "unknown"
    ]
    groups: dict[str, tuple[str, str | None]] = {}
    margin_source = record.margin_source
    if margin_source is None and (
        record.margin_balance is not None
        or record.margin_change is not None
        or record.short_balance is not None
        or parts[0] in chip_provenance.MARGIN_SOURCES
    ):
        margin_source = next(
            (part for part in parts if part in chip_provenance.MARGIN_SOURCES),
            parts[-1],
        )
    if margin_source is not None:
        groups[chip_provenance.MARGIN] = (
            margin_source,
            record.margin_data_as_of or record.data_as_of,
        )
    if parts[0] != margin_source:
        groups[chip_provenance.INSTITUTIONAL] = (parts[0], record.data_as_of)
    return groups


def _upsert_official_chip(
    db: Session,
    record: Any,
    instruments: dict[tuple[str, str], Instrument],
    raw_payload_id: int | None,
    *,
    margin_raw_payload_id: int | None = None,
    overwrite: bool = True,
    conflicts: list[dict[str, Any]] | None = None,
    fills: list[dict[str, Any]] | None = None,
    revisions: list[dict[str, Any]] | None = None,
    create: bool = True,
) -> bool:
    """Persist one official chip snapshot without manufacturing missing values.

    ``raw_payload_id`` is the capture of ``record.payload_sha256`` and
    ``margin_raw_payload_id`` that of ``record.margin_payload_sha256`` when the
    record merges two captures.  Each value group keeps its own provenance
    (Issue #395): a new row, ``overwrite``, or a group the row did not have
    yet points the group at this capture; filling an empty field of a group
    the row already has keeps that group's provenance and records a value fill.

    With ``revisions`` (a list the caller keeps), a capture of the same
    official institutional file taken later than the stored row's capture
    replaces differing institutional values, and each replaced row's old and
    new values are appended to it (Issue #387).  Without it (instrument
    repair) institutional values follow the fill-only rule.  ``create=False``
    only updates an existing row.
    """

    instrument = instruments.get((record.exchange, record.symbol))
    if not instrument or instrument.instrument_type == "index":
        return False
    row = db.scalar(
        select(ChipSnapshot).where(
            ChipSnapshot.instrument_id == instrument.id,
            ChipSnapshot.trading_date == record.trading_date,
        )
    )
    is_new = row is None
    if is_new and not create:
        return False
    if is_new:
        row = ChipSnapshot(
            instrument_id=instrument.id,
            trading_date=record.trading_date,
        )
        db.add(row)
    label = f"chip_snapshots:{instrument.exchange}:{instrument.symbol}:{record.trading_date.isoformat()}"
    incoming = _chip_record_groups(record)
    raw_ids = {
        chip_provenance.INSTITUTIONAL: raw_payload_id,
        chip_provenance.MARGIN: margin_raw_payload_id
        if record.margin_payload_sha256 not in (None, record.payload_sha256)
        else raw_payload_id,
    }
    stored: chip_provenance.Groups = (
        {group: None for group in chip_provenance.GROUPS}
        if is_new
        else chip_provenance.stored_groups(row)
    )
    institutional = incoming.get(chip_provenance.INSTITUTIONAL)
    revise = (
        not is_new
        and not overwrite
        and revisions is not None
        and institutional is not None
        and _is_later_institutional_capture(
            db,
            stored[chip_provenance.INSTITUTIONAL],
            institutional[0],
            instrument.exchange,
            raw_payload_id,
        )
    )
    revised: dict[str, dict[str, Any]] = {}
    stored_margin = stored[chip_provenance.MARGIN]
    # The short balance comes only from the capture the row's margin group
    # cites (Issue #662): a row written before #662 keeps its margin group on
    # capture A, so a later capture B does not fill it (``chips short-balance``
    # fills it from A).  A new row, ``overwrite`` and a row without a margin
    # group point the group at this capture.
    other_margin_capture = (
        not is_new
        and not overwrite
        and stored_margin is not None
        and stored_margin.raw_payload_id != raw_ids[chip_provenance.MARGIN]
    )
    changed = _apply_official_values(
        row,
        {
            "foreign_buy": _safe_float(record.foreign_buy),
            "trust_buy": _safe_float(record.trust_buy),
            "dealer_buy": _safe_float(record.dealer_buy),
            "margin_balance": _safe_float(record.margin_balance),
            "margin_change": _safe_float(record.margin_change),
            "short_balance": None
            if other_margin_capture
            else _safe_float(record.short_balance),
        },
        is_new=is_new,
        overwrite=overwrite,
        conflicts=conflicts,
        label=label,
        revisable=INSTITUTIONAL_FIELDS if revise else (),
        revised=revised,
    )
    stored_institutional = stored[chip_provenance.INSTITUTIONAL]
    if revised and revisions is not None:
        revisions.append(
            {
                "table": "chip_snapshots",
                "exchange": instrument.exchange,
                "symbol": instrument.symbol,
                "trading_date": record.trading_date.isoformat(),
                "fields": revised,
                "stored_raw_payload_id": None
                if stored_institutional is None
                else stored_institutional.raw_payload_id,
                "raw_payload_id": raw_payload_id,
            }
        )
    groups = dict(stored)
    replaced = False
    for group, (source, data_as_of) in incoming.items():
        group_changed = [
            name for name in chip_provenance.GROUP_FIELDS[group] if name in changed
        ]
        if not group_changed:
            continue
        if (
            is_new
            or overwrite
            or stored[group] is None
            # A revised row now holds the later capture's institutional values.
            or (group == chip_provenance.INSTITUTIONAL and bool(revised))
        ):
            groups[group] = GroupProvenance(
                source,
                raw_ids[group],
                _as_datetime(data_as_of, record.trading_date),
                utcnow(),
            )
            replaced = True
        elif fills is not None:
            fills.append(
                {
                    "table": "chip_snapshots",
                    "exchange": instrument.exchange,
                    "symbol": instrument.symbol,
                    "trading_date": record.trading_date.isoformat(),
                    "fields": sorted(group_changed),
                    "raw_payload_id": raw_ids[group],
                }
            )
    if replaced:
        chip_provenance.write_groups(row, groups)
    return True


# The official 減除股利參考價 is published in 0.01 units and is cut, not
# rounded (TWSE 4912 2026-09-10: 97.50 - 0.800477 = 96.6995, published
# 96.69), so a correct row's implied price is off by less than 0.01.  Twice
# that unit leaves room for the cut and float noise, while the A1 rows
# (#386: 4549 implied 34.17 vs 101.47) are off by tens of yuan.
ACTION_REFERENCE_TOLERANCE = 0.02
# (before close, 減除股利參考價) keys: TPEx OpenAPI/exDailyQ, then TWSE TWT49U.
_OFFICIAL_ACTION_PRICES = (
    ("ClosePriceBeforeExRightsDiviend", "DividendDeductedQuote"),
    ("除權息前收盤價", "減除股利參考價"),
)
# Before 98-01-01 the official reference counted 員工紅利轉增資 as free shares
# (TWSE 營業細則第 67 條, amended 97-01 for 員工分紅費用化, effective
# 98-01-01; TWSE 97 年報 P24), but the fields only carry the shareholders'
# ratio, so an ex-right with employee bonus shares misses the reference by
# that extra dilution (#891: 3514 2008-05-05, 300 股 per thousand plus
# 693,450 股, reference 260.36 against the fields' 261.54).
EMPLOYEE_BONUS_COUNTED_BEFORE = date(2009, 1, 1)
# The extra ratio of the #891 rows is at most 0.0465 (median 0.0083).
EMPLOYEE_BONUS_MAX_RATIO = 0.06
EMPLOYEE_BONUS_BASIS = "employee_bonus_before_2009"
TWSE_EMPLOYEE_BONUS_KEY = "B. 員工紅利轉增資"


def _employee_bonus_ratio(
    action: ActionRecord | CorporateAction,
    details: dict[str, Any],
    before: float,
    deducted: float,
    *,
    tpex: bool,
) -> float | None:
    """The extra free-share ratio employee bonus shares explain, or None.

    All hold: dated before EMPLOYEE_BONUS_COUNTED_BEFORE, no split, a
    positive shareholders' ratio, the official 減除股利參考價 implying
    ``0 < e <= EMPLOYEE_BONUS_MAX_RATIO`` more free shares than the fields
    (``(before - cash) / deducted - 1 - ratio``; 減除股利參考價 leaves out a
    cash capital increase, so a subscription row is measured the same way),
    and on TWSE a positive 員工紅利轉增資 in the TWT49UDetail.  TPEx exDailyQ
    publishes no employee bonus column, so the first four decide there.
    """
    ratio = action.stock_dividend_ratio
    if (
        action.action_date >= EMPLOYEE_BONUS_COUNTED_BEFORE
        or action.split_ratio
        or not ratio
        or ratio <= 0
    ):
        return None
    if not tpex:
        detail = details.get("detail")
        bonus = (
            parse_number(detail.get(TWSE_EMPLOYEE_BONUS_KEY))
            if isinstance(detail, dict)
            else None
        )
        if bonus is None or bonus <= 0:
            return None
    extra = (before - (action.cash_dividend or 0.0)) / deducted - 1.0 - ratio
    if 0 < extra <= EMPLOYEE_BONUS_MAX_RATIO:
        return extra
    return None


def action_factor_check(
    action: ActionRecord | CorporateAction,
) -> dict[str, Any] | None:
    """Compare the factor of a row's fields with the official price ratio.

    The official side is 減除股利參考價 / 除權息前收盤價: the published
    price after cash and free-share dividends, without a cash capital
    increase (現金增資認購), which the fields do not carry (3691 2026-10-27:
    109.00 / 109.00); the price factor takes that from 除權息參考價
    (``_corporate_action_factor``, #394).  ``None`` when the row publishes no
    official prices (TWT48U), so nothing can be compared.

    A row off by more than the tolerance still passes, with ``basis``
    EMPLOYEE_BONUS_BASIS and its ``employee_bonus_ratio``, when employee
    bonus shares the reference counted before 2009 explain the gap
    (``_employee_bonus_ratio``, #891); its price factor is then the official
    ratio (``official_reference_factor``).
    """
    details = (
        action.details if isinstance(action, ActionRecord) else action.details_json
    ) or {}
    for before_key, deducted_key in _OFFICIAL_ACTION_PRICES:
        before = _safe_float(parse_number(details.get(before_key)))
        deducted = _safe_float(parse_number(details.get(deducted_key)))
        if before and deducted and before > 0 and deducted > 0:
            break
    else:
        return None
    result = _field_reference_check(action, before, deducted)
    if not result["passed"]:
        extra = _employee_bonus_ratio(
            action,
            details,
            before,
            deducted,
            tpex=before_key == _OFFICIAL_ACTION_PRICES[0][0],
        )
        if extra is not None:
            result.update(
                passed=True,
                basis=EMPLOYEE_BONUS_BASIS,
                employee_bonus_ratio=round(extra, 8),
            )
    return result


def _field_reference_check(
    action: ActionRecord | CorporateAction, before: float, deducted: float
) -> dict[str, Any]:
    """The fields' implied 減除股利參考價 against the published one (#386)."""
    probe = CorporateAction(
        action_date=action.action_date,
        action_type=action.action_type,
        cash_dividend=action.cash_dividend,
        stock_dividend_ratio=action.stock_dividend_ratio,
        split_ratio=action.split_ratio,
        reference_price=action.reference_price,
        details_json={},
    )
    field_factor, _applied = _corporate_action_factor(
        [probe], fallback_reference_prices={action.action_date: before}
    )
    implied = field_factor * before
    return {
        "field_factor": round(field_factor, 10),
        "official_factor": round(deducted / before, 10),
        "implied_reference": round(implied, 6),
        "official_reference": deducted,
        "close_before": before,
        "difference": round(abs(implied - deducted), 6),
        "tolerance": ACTION_REFERENCE_TOLERANCE,
        "passed": abs(implied - deducted) <= ACTION_REFERENCE_TOLERANCE,
    }


def reference_factor_only(action: ActionRecord | CorporateAction) -> bool:
    """A TWT49U ex-right TWSE published without its breakdown (#821).

    Its fields are empty on purpose, so the write guard has nothing to
    compare; its factor is the published 除權息參考價 / 除權息前收盤價.
    """
    from worker.sources import TWSE_REFERENCE_FACTOR_SOURCE

    details = (
        action.details if isinstance(action, ActionRecord) else action.details_json
    ) or {}
    return details.get("factor_source") == TWSE_REFERENCE_FACTOR_SOURCE


def _upsert_action(
    db: Session,
    action: ActionRecord,
    instruments: dict[tuple[str, str], Instrument],
    raw_payload_id: int | None,
) -> None:
    instrument = instruments.get((action.exchange, action.symbol))
    if not instrument:
        return
    row = db.scalar(
        select(CorporateAction).where(
            CorporateAction.instrument_id == instrument.id,
            CorporateAction.action_date == action.action_date,
            CorporateAction.action_type == action.action_type,
        )
    )
    check = None if reference_factor_only(action) else action_factor_check(action)
    if check is None and row is not None:
        stored_check = action_factor_check(row)
        if stored_check is not None and stored_check["passed"]:
            # A row the official result tables wrote and the prices confirm
            # is not overwritten by an unchecked one (TWT48U, which has no
            # official prices): the daily feed only adds new events (#386).
            return
    quality_key = f"{action.exchange}:{action.symbol}:{action.action_type}"
    if check is not None and not check["passed"]:
        # The fields disagree with the official prices: keep the published
        # row as evidence but no factor (#386).
        _upsert_quality(
            db,
            "corporate_action",
            quality_key,
            action.action_date,
            "factor_mismatch",
            ["cash_dividend", "stock_dividend_ratio", "split_ratio"],
            {
                **check,
                "cash_dividend": action.cash_dividend,
                "stock_dividend_ratio": action.stock_dividend_ratio,
                "split_ratio": action.split_ratio,
            },
            source=action.exchange.lower(),
        )
        action = replace_record(
            action,
            cash_dividend=None,
            stock_dividend_ratio=None,
            split_ratio=None,
            details={**action.details, "factor_check": check},
        )
    elif check is not None and check.get("basis"):
        # Passed only because employee bonus shares explain the gap (#891):
        # keep the comparison with the row, like a rejected one.
        action = replace_record(
            action, details={**action.details, "factor_check": check}
        )
    if (
        check is not None
        and check["passed"]
        and db.scalar(
            select(DataQuality.id).where(
                DataQuality.entity_type == "corporate_action",
                DataQuality.entity_key == quality_key,
                DataQuality.as_of_date == action.action_date,
            )
        )
    ):
        _upsert_quality(
            db,
            "corporate_action",
            quality_key,
            action.action_date,
            "complete",
            [],
            check,
            source=action.exchange.lower(),
        )
    if not row:
        row = CorporateAction(
            instrument_id=instrument.id,
            action_date=action.action_date,
            action_type=action.action_type,
        )
        db.add(row)
    row.cash_dividend = action.cash_dividend
    row.stock_dividend_ratio = action.stock_dividend_ratio
    row.split_ratio = action.split_ratio
    row.reference_price = action.reference_price
    row.details_json = action.details
    row.source = action.exchange.lower()
    row.raw_payload_id = raw_payload_id
    row.data_as_of = action.action_date.isoformat()


# data_json keys that describe a row's announcement_date (Issue #529); they stay
# with the date when a later write keeps it.
# The availability date's basis; the foreign-issuer keys (#1101) only on the
# rows that rule applies to.
ANNOUNCEMENT_KEYS = (
    "announcement_basis",
    "statutory_deadline",
    "deadline_calendar",
    "deadline_rule",
    "foreign_issuer_basis",
)


def first_seen_announcement(
    row: FundamentalSnapshot | MonthlyRevenue,
    announcement: date | None,
    details: dict[str, Any],
) -> tuple[date | None, dict[str, Any]]:
    """The earlier of the stored and the new availability date, and the details.

    Quarterly reports and monthly revenue (Issue #530) share the rule.

    The snapshot feeds restamp 出表日期 every time they are published again, so
    overwriting it hid a quarter long after it was announced (2330 115Q2 read
    2026-10-30).  The first, earliest date is kept; when the stored one wins,
    its basis keys (``ANNOUNCEMENT_KEYS``) are carried into the new details.
    """

    stored = row.announcement_date
    if stored is None or (announcement is not None and announcement < stored):
        return announcement, details
    carried = {
        key: (row.data_json or {})[key]
        for key in ANNOUNCEMENT_KEYS
        if key in (row.data_json or {})
    }
    kept = {
        key: value for key, value in details.items() if key not in ANNOUNCEMENT_KEYS
    }
    return stored, {**kept, **carried}


def _upsert_fundamental(
    db: Session,
    fundamental: FundamentalRecord,
    instruments: dict[tuple[str, str], Instrument],
    raw_payload_id: int | None,
) -> None:
    instrument = instruments.get((fundamental.exchange, fundamental.symbol))
    if not instrument:
        return
    row = db.scalar(
        select(FundamentalSnapshot).where(
            FundamentalSnapshot.instrument_id == instrument.id,
            FundamentalSnapshot.period_end == fundamental.period_end,
            FundamentalSnapshot.fiscal_period == fundamental.fiscal_period,
        )
    )
    if not row:
        row = FundamentalSnapshot(
            instrument_id=instrument.id,
            period_end=fundamental.period_end,
            fiscal_period=fundamental.fiscal_period,
        )
        db.add(row)
    row.announcement_date, row.data_json = first_seen_announcement(
        row, fundamental.announcement_date, fundamental.details
    )
    row.revenue = fundamental.revenue
    row.eps = fundamental.eps
    row.roe = fundamental.roe
    row.source = fundamental.source
    row.raw_payload_id = raw_payload_id
    row.data_as_of = fundamental.period_end.isoformat()
    row.collected_at = utcnow()


# ``db.info`` key: the Events a collect wrote, by id, for its news projection.
TOUCHED_EVENTS_KEY = "stock_lab_touched_events"


def _upsert_event(
    db: Session,
    event: EventRecord,
    instruments: dict[tuple[str, str], Instrument],
    raw_payload_id: int | None,
) -> Event | None:
    """Upsert one official event; returns its row (None outside the universe).

    Inside a collect the row is also recorded in ``db.info`` (both the batch's
    events and ``mops_events.fill_gap_dates``), so the collect projects the
    Events it touched instead of every stored one (Issue #715).
    """

    row = _write_event(db, event, instruments, raw_payload_id)
    touched = db.info.get(TOUCHED_EVENTS_KEY)
    if row is not None and touched is not None:
        touched[row.id] = row
    return row


def _write_event(
    db: Session,
    event: EventRecord,
    instruments: dict[tuple[str, str], Instrument],
    raw_payload_id: int | None,
) -> Event | None:
    instrument = instruments.get((event.exchange, event.symbol))
    if not instrument:
        return None
    rows = db.scalars(
        select(Event).where(
            Event.instrument_id == instrument.id,
            Event.event_date == event.event_date,
            Event.event_type == event.event_type,
        )
    ).all()
    row = next((item for item in rows if item.title == event.title), None)
    announced = _announcement_time(event)
    if announced:
        # The snapshot feed and the dated MOPS list (Issue #464) disambiguate
        # same-subject announcements independently; the announcement time is
        # what identifies one announcement across them.
        base = _base_event_title(event.title)
        same = next(
            (
                item
                for item in rows
                if _stored_announcement_time(item) == announced
                and _base_event_title(item.title) == base
            ),
            None,
        )
        if same is not None:
            row = same
        elif row is not None and _stored_announcement_time(row) not in {"", announced}:
            # Same title, another announcement: keep both rows.
            title = f"{base}（發言時間 {announced}）"
            event = replace_record(event, title=title)
            row = next((item for item in rows if item.title == title), None)
    if row is not None and not event.description and row.description:
        # A row with the announcement text (the snapshot feed) keeps its
        # content and provenance; the dated list has subjects only.
        return row
    if not row:
        row = Event(
            instrument_id=instrument.id,
            event_date=event.event_date,
            event_type=event.event_type,
            title=event.title,
        )
        db.add(row)
        # Two feeds in one batch can carry the same announcement; flush so the
        # second sees this row instead of inserting a duplicate.
        db.flush()
    row.description = event.description
    row.details_json = event.details
    row.source = event.source
    row.endpoint = event.endpoint
    row.raw_payload_id = raw_payload_id
    row.data_as_of = event.event_date.isoformat()
    row.collected_at = utcnow()
    return row


_TITLE_SUFFIX = re.compile(r"（(發言時間 \d{2}:\d{2}:\d{2}|#\d+)）$")


def _base_event_title(title: str) -> str:
    """The subject without the same-day disambiguation suffixes (#204)."""

    previous = None
    while previous != title:
        previous, title = title, _TITLE_SUFFIX.sub("", title)
    return title


def _stored_announcement_time(row: Event) -> str:
    details = row.details_json or {}
    return _announcement_time(
        EventRecord(
            symbol="",
            event_date=row.event_date,
            event_type=row.event_type,
            title=row.title,
            details=details if isinstance(details, dict) else {},
        )
    )


_OFFICIAL_INDUSTRY_NAMES_ZH = dict(INDUSTRY_DISPLAY_ZH)

_ETF_CATEGORY_NAMES_ZH = {
    "equity": "股票型 ETF",
    "bond": "債券型 ETF",
    "commodity": "商品型 ETF",
    "leveraged": "槓桿型 ETF",
    "inverse": "反向型 ETF",
    "mixed": "多元資產 ETF",
}


def _official_industry_label(
    value: str | None, exchange: str | None = None
) -> str | None:
    """Return the exchange-normalised official industry label.

    ``exchange`` is optional only for compatibility with older callers that
    already pass a canonical English label.  Numeric source values must carry
    their exchange so TWSE and TPEx code namespaces cannot collide.
    """

    return canonical_industry_label(exchange, value)


def _official_group_id(exchange: str, kind: str, label: str) -> str:
    # Industry and ETF leaderboards are market-wide.  The exchange is kept on
    # the membership provenance rather than partitioning the group identity.
    del exchange
    return canonical_group_id(kind, label)


OFFICIAL_INDUSTRY_SOURCE = "TWSE/TPEx official OpenAPI"


def ensure_official_industry_group(db: Session, label: str) -> ThemeGroup:
    """Get or create the canonical industry group and keep its display name current.

    Callers validate the group's identity first; only ``display_name_zh`` is
    synchronised so a renamed ``INDUSTRY_DISPLAY_ZH`` entry reaches existing rows.
    """
    group_id = canonical_group_id("industry", label)
    group = db.get(ThemeGroup, group_id)
    if group is None:
        group = ThemeGroup(
            id=group_id,
            name=f"Industry · {label}",
            group_type="official_industry",
            definition_version="official-v1",
            source=OFFICIAL_INDUSTRY_SOURCE,
            active=True,
            display_name_zh=INDUSTRY_DISPLAY_ZH[label],
            display_description_zh="依官方共同產業分類建立的市場族群。",
            display_category="股票族群",
            name_source="TWSE/TPEx official classification",
            name_status="official",
        )
        db.add(group)
        db.flush()
    elif group.display_name_zh != INDUSTRY_DISPLAY_ZH[label]:
        group.display_name_zh = INDUSTRY_DISPLAY_ZH[label]
    return group


def _industry_observations(
    db: Session,
    records: Iterable[InstrumentRecord],
    instruments: dict[tuple[str, str], Instrument],
    payloads: Iterable[FetchedPayload],
    score_date: date,
    observed_now: datetime,
    run_id: int | None,
) -> dict[str, Any]:
    """Preflight then project current industry observations, never effective history."""

    def utc(value: datetime) -> datetime:
        if not isinstance(value, datetime):
            raise OfficialDataError("industry observation requires a capture timestamp")
        return (
            value.replace(tzinfo=timezone.utc)
            if value.tzinfo is None
            else value.astimezone(timezone.utc)
        )

    now = utc(observed_now)
    captures = list(payloads)
    plans = []
    receipts = []
    seen = set()
    official = "TWSE/TPEx official OpenAPI"
    for record in records:
        if record.instrument_type not in {"stock", "ipo", "etf", "index"}:
            raise OfficialDataError(
                "unsupported instrument type for official membership"
            )
        key = (record.exchange, record.symbol)
        if key in seen:
            raise OfficialDataError("duplicate industry observation for instrument")
        seen.add(key)
        if record.instrument_type not in {"stock", "ipo"}:
            continue
        instrument = instruments.get(key)
        if instrument is None:
            raise OfficialDataError("industry observation has no normalized instrument")
        endpoints = {
            "TWSE": {TWSE_LISTED_ENDPOINT, TWSE_NEW_LISTING_ENDPOINT}
            if record.instrument_type == "ipo"
            else {TWSE_LISTED_ENDPOINT},
            "TPEx": {TPEX_LISTED_ENDPOINT},
        }.get(record.exchange, set())
        matches = [
            p
            for p in captures
            if record.payload_sha256
            and p.sha256 == record.payload_sha256
            and p.source == record.exchange.lower()
            and p.endpoint in endpoints
        ]
        if len(matches) != 1:
            raise OfficialDataError(
                "industry observation requires one authoritative universe capture"
            )
        capture = matches[0]
        captured = utc(capture.collected_at)
        if captured > now:
            raise OfficialDataError("industry observation capture is in the future")
        day = captured.astimezone(timezone(timedelta(hours=8))).date()
        raw = (
            db.scalar(
                select(RawPayload).where(
                    RawPayload.ingestion_run_id == run_id,
                    RawPayload.source == capture.source,
                    RawPayload.endpoint == capture.endpoint,
                    RawPayload.sha256 == capture.sha256,
                )
            )
            if run_id is not None
            else None
        )
        if run_id is not None and raw is None:
            raise OfficialDataError("industry observation has no persisted raw capture")
        new_listing_only = capture.endpoint == TWSE_NEW_LISTING_ENDPOINT
        value = str(record.industry or "").strip()
        if not new_listing_only and not value:
            raise OfficialDataError("missing industry classification evidence")
        if not new_listing_only and not (value.isascii() and value.isdigit()):
            raise OfficialDataError(
                "ambiguous nonnumeric industry classification evidence"
            )
        label = (
            canonical_industry_label(record.exchange, value)
            if value.isascii() and value.isdigit()
            else None
        )
        receipt = {
            "exchange": record.exchange,
            "symbol": record.symbol,
            "source": capture.source,
            "endpoint": capture.endpoint,
            "sha256": capture.sha256,
            "captured_at_utc": captured.isoformat(),
            "observed_date": day.isoformat(),
            "score_date": score_date.isoformat(),
            "raw_payload_id": raw.id if raw else None,
            "stored_raw_collected_at_utc": utc(raw.collected_at).isoformat()
            if raw
            else None,
            "time_semantics": "current_source_observation_not_classification_effective_date",
            "raw_time_relationship": "stored_raw_may_be_earlier_identical_content_capture",
            "raw_classification": record.industry,
            "classification_status": "unresolved"
            if new_listing_only
            else ("known" if label else "unknown_special_or_unsupported"),
            "status": "unresolved_new_listing_only"
            if new_listing_only
            else ("skipped_after_score_date" if day > score_date else "applied"),
        }
        receipts.append(receipt)
        if new_listing_only or day > score_date:
            continue
        target_id = canonical_group_id("industry", label) if label else None
        group = db.get(ThemeGroup, target_id) if target_id else None
        if group and (
            group.name != f"Industry · {label}"
            or group.group_type != "official_industry"
            or group.definition_version != "official-v1"
            or group.source != official
            or not group.active
        ):
            raise OfficialDataError("canonical industry group identity conflict")
        periods = db.execute(
            select(GroupMembership, ThemeGroup)
            .join(ThemeGroup)
            .where(
                GroupMembership.instrument_id == instrument.id,
            )
        ).all()
        history = []
        expected_source = f"{official}; exchange={record.exchange}"
        for membership, parent in periods:
            if membership.source not in {
                official,
                f"{official}; exchange=TWSE",
                f"{official}; exchange=TPEx",
            }:
                # A manual row at the same unique key cannot be repurposed.
                if target_id == membership.group_id and membership.valid_from == day:
                    raise OfficialDataError(
                        "manual membership conflicts with industry observation"
                    )
                continue
            if parent.group_type != "official_industry" and not parent.id.startswith(
                "official-industry-"
            ):
                continue
            if membership.source not in {official, expected_source}:
                raise OfficialDataError(
                    "official industry membership exchange conflict"
                )
            if membership.valid_from > day or (
                membership.valid_to is not None
                and membership.valid_to < membership.valid_from
            ):
                raise OfficialDataError("future or inverted industry membership period")
            history.append(membership)
        history.sort(key=lambda row: row.valid_from)
        for previous, current in zip(history, history[1:]):
            if previous.valid_to is None or previous.valid_to >= current.valid_from:
                raise OfficialDataError(
                    "overlapping official industry membership periods"
                )
        active = [row for row in history if row.valid_to is None or row.valid_to >= day]
        current = active[0] if active else None
        if current and current.valid_to is not None:
            raise OfficialDataError("closed industry period overlaps observation")
        if current and current.group_id != target_id and current.valid_from == day:
            raise OfficialDataError(
                "same-day industry transition cannot preserve daily history"
            )
        plans.append(
            (instrument, day, label, target_id, group, current, expected_source)
        )

    # No membership or group mutation until every ordinary record passes.
    for instrument, day, label, target_id, group, current, source in plans:
        if target_id:
            ensure_official_industry_group(db, label)
        if current and current.group_id == target_id:
            continue
        if current:
            current.valid_to = day - timedelta(days=1)
        if target_id:
            _ensure_membership(db, target_id, instrument.id, day, source=source)
            db.flush()
    skipped = sum(r["status"] == "skipped_after_score_date" for r in receipts)
    unresolved = sum(r["status"] == "unresolved_new_listing_only" for r in receipts)
    return {
        "version": "industry-observation-v1",
        "observations": receipts,
        "status": "partial" if skipped or unresolved else "observed",
        "scope": "ordinary_industry_only",
        "skipped_count": skipped,
        "unresolved_count": unresolved,
        "warnings": (["industry_observation_after_score_date"] if skipped else [])
        + (["industry_unresolved_new_listing_only"] if unresolved else []),
    }


def _nonindustry_observations(
    db: Session,
    records: list[InstrumentRecord],
    instruments: dict[tuple[str, str], Instrument],
    captures: list[FetchedPayload],
    score_date: date,
    observed_now: datetime,
    run_id: int | None,
    previous_listing_dates: dict[int, date | None] | None = None,
) -> dict[str, Any]:
    """Project ETF heuristics and bounded listing observations in separate domains.

    ``previous_listing_dates`` are the instruments' listing dates (by id)
    before this collect wrote them (Issue #848); without it, the stored
    instrument's.
    """
    official = "TWSE/TPEx official OpenAPI"
    hot_id = canonical_group_id("new-listings", "new-listings")
    results: dict[str, Any] = {
        domain: {
            "version": f"{domain}-observation-v1",
            "scope": domain,
            "observations": [],
            "status": "observed",
            "skipped_count": 0,
            "unresolved_count": 0,
            "warnings": [],
        }
        for domain in ("etf", "newlisting")
    }
    plans = []
    # Issue #848: one plan per instrument and domain, so two records of one
    # instrument in a collect cannot both open a period.
    planned: dict[tuple[str, int], tuple[str | None, date | None]] = {}

    def utc(value: datetime) -> datetime:
        if not isinstance(value, datetime):
            raise OfficialDataError(
                "membership observation requires a capture timestamp"
            )
        return (
            value.replace(tzinfo=timezone.utc)
            if value.tzinfo is None
            else value.astimezone(timezone.utc)
        )

    now = utc(observed_now)
    for record in records:
        key = (record.exchange, record.symbol)
        who = f": {record.exchange} {record.symbol}"
        if record.instrument_type == "index":
            for domain in results:
                results[domain]["observations"].append(
                    {
                        "exchange": record.exchange,
                        "symbol": record.symbol,
                        "status": "unresolved_synthetic_index",
                        "score_date": score_date.isoformat(),
                        "reason": "no authoritative universe type-transition evidence; history retained",
                    }
                )
            continue
        instrument = instruments.get(key)
        if instrument is None:
            raise OfficialDataError(
                "membership observation has no normalized instrument"
            )
        endpoints = (
            {"TWSE": {TWSE_ETF_ENDPOINT}, "TPEx": {TPEX_ETF_ENDPOINT}}
            if record.instrument_type == "etf"
            else {
                "TWSE": {TWSE_LISTED_ENDPOINT, TWSE_NEW_LISTING_ENDPOINT}
                if record.instrument_type == "ipo"
                else {TWSE_LISTED_ENDPOINT},
                "TPEx": {TPEX_LISTED_ENDPOINT},
            }
        ).get(record.exchange, set())
        matches = [
            p
            for p in captures
            if record.payload_sha256
            and p.sha256 == record.payload_sha256
            and p.source == record.exchange.lower()
            and p.endpoint in endpoints
        ]
        if len(matches) != 1:
            raise OfficialDataError(
                "ETF/listing observation requires one authoritative universe capture"
            )
        capture = matches[0]
        captured = utc(capture.collected_at)
        if captured > now:
            raise OfficialDataError("ETF/listing observation capture is in the future")
        day = captured.astimezone(timezone(timedelta(hours=8))).date()
        raw = (
            db.scalar(
                select(RawPayload).where(
                    RawPayload.ingestion_run_id == run_id,
                    RawPayload.source == capture.source,
                    RawPayload.endpoint == capture.endpoint,
                    RawPayload.sha256 == capture.sha256,
                )
            )
            if run_id is not None
            else None
        )
        if run_id is not None and raw is None:
            raise OfficialDataError(
                "ETF/listing observation has no persisted raw capture"
            )
        evidence = {
            "exchange": record.exchange,
            "symbol": record.symbol,
            "instrument_type": record.instrument_type,
            "source": capture.source,
            "endpoint": capture.endpoint,
            "sha256": capture.sha256,
            "captured_at_utc": captured.isoformat(),
            "observed_date": day.isoformat(),
            "score_date": score_date.isoformat(),
            "raw_payload_id": raw.id if raw else None,
            "stored_raw_collected_at_utc": utc(raw.collected_at).isoformat()
            if raw
            else None,
            "raw_time_relationship": "stored_raw_may_be_earlier_identical_content_capture",
        }
        for domain in results:
            receipt = {
                **evidence,
                "status": "applied",
                "action": "unchanged",
                "time_semantics": "current_source_observation_not_classification_effective_date",
            }
            results[domain]["observations"].append(receipt)
            if domain == "etf":
                receipt.update(
                    classification_method="local_heuristic_from_official_universe",
                    classification_method_version="normalize_etf_category-v1",
                    normalized_category=record.etf_category,
                )
            else:
                receipt.update(
                    listing_date=record.listing_date.isoformat()
                    if record.listing_date
                    else None,
                    window_days=60,
                    window_end_inclusive=True,
                    time_semantics="observed_listing_window_no_pre_capture_membership_claim",
                )
            if day > score_date:
                receipt["status"] = "skipped_after_score_date"
                continue
            target_id = None
            expiry = None
            name = None
            if domain == "etf" and record.instrument_type == "etf":
                if record.etf_category not in ETF_CATEGORIES:
                    raise OfficialDataError(
                        "missing or ambiguous ETF classification evidence"
                    )
                target_id = canonical_group_id("etf", record.etf_category)
                name = f"ETF · {record.etf_category}"
            elif domain == "newlisting" and record.instrument_type in {"stock", "ipo"}:
                if record.listing_date is None:
                    receipt["status"] = "unresolved_missing_listing_date"
                    continue
                expiry = record.listing_date + timedelta(days=60)
                receipt["window_expires_on"] = expiry.isoformat()
                if record.listing_date <= day <= expiry:
                    target_id = hot_id
                    name = "New listings"
            group_type = "etf" if domain == "etf" else "daily_hot_group"
            if (
                domain == "newlisting"
                and record.instrument_type == "etf"
                and record.listing_date
            ):
                expiry = record.listing_date + timedelta(days=60)
            if domain == "newlisting":
                plan_key = (domain, instrument.id)
                if plan_key in planned:
                    if planned[plan_key] != (target_id, expiry):
                        raise OfficialDataError(
                            f"conflicting {domain} records for one instrument{who}"
                        )
                    receipt["action"] = "duplicate_record"
                    continue
                planned[plan_key] = (target_id, expiry)
            group = db.get(ThemeGroup, target_id) if target_id else None
            if group and (
                group.name != name
                or group.group_type != group_type
                or group.definition_version != "official-v1"
                or group.source != official
                or not group.active
            ):
                raise OfficialDataError(
                    f"canonical {domain} group identity conflict{who}"
                )
            history = []
            expected_source = f"{official}; exchange={record.exchange}"
            for membership, parent in db.execute(
                select(GroupMembership, ThemeGroup)
                .join(ThemeGroup)
                .where(
                    GroupMembership.instrument_id == instrument.id,
                )
            ).all():
                if membership.source not in {
                    official,
                    f"{official}; exchange=TWSE",
                    f"{official}; exchange=TPEx",
                }:
                    if (
                        membership.group_id == target_id
                        and membership.valid_from == day
                    ):
                        raise OfficialDataError(
                            f"manual membership conflicts with {domain} observation"
                            f"{who}"
                        )
                    continue
                in_domain = (
                    parent.id.startswith("official-etf-")
                    if domain == "etf"
                    else parent.id == hot_id
                )
                if not in_domain:
                    continue
                expected_name = (
                    next(
                        (
                            f"ETF · {category}"
                            for category in ETF_CATEGORIES
                            if canonical_group_id("etf", category) == parent.id
                        ),
                        None,
                    )
                    if domain == "etf"
                    else "New listings"
                )
                if (
                    parent.group_type != group_type
                    or parent.source != official
                    or parent.definition_version != "official-v1"
                    or not parent.active
                    or parent.name != expected_name
                ):
                    raise OfficialDataError(
                        f"canonical {domain} history identity conflict{who}"
                    )
                if membership.source not in {official, expected_source}:
                    raise OfficialDataError(
                        f"official {domain} membership exchange conflict{who}"
                    )
                if membership.valid_from > day or (
                    membership.valid_to is not None
                    and membership.valid_to < membership.valid_from
                ):
                    raise OfficialDataError(
                        f"future or inverted {domain} membership period{who}"
                    )
                history.append(membership)
            history.sort(key=lambda row: row.valid_from)
            for previous, current in zip(history, history[1:]):
                if previous.valid_to is None or previous.valid_to >= current.valid_from:
                    raise OfficialDataError(
                        f"overlapping official {domain} membership periods{who}"
                    )
            if (
                record.instrument_type in {"stock", "ipo"}
                and record.listing_date
                and record.listing_date > day
                and history
            ):
                raise OfficialDataError(
                    f"future listing date conflicts with existing {domain} history{who}"
                )
            active = [
                row for row in history if row.valid_to is None or row.valid_to >= day
            ]
            current = active[0] if active else None
            previous = (
                previous_listing_dates.get(instrument.id)
                if previous_listing_dates is not None
                else instrument.listing_date
            )
            if current and current.valid_to is not None:
                # Issue #846: the official listing date of a stock changed
                # while its bounded window covers the day (TPEx 6874 read
                # 2026-10-05 on 11/18 and 2022-12-14 on 11/19).  The observed
                # days stay: out of the new window, the period closes the day
                # before; still in it, only its unobserved end moves to the new
                # expiry (Issue #848), so a date flipping between two values
                # in the window keeps one period.  It is a revision only when
                # the date differs from the one adopted before this collect; a
                # period that does not match an unchanged date, or that opened
                # today, is still rejected.
                if (
                    domain == "newlisting"
                    and record.instrument_type in {"stock", "ipo"}
                    and current.valid_to != expiry
                    and current.valid_from < day
                    and previous is not None
                    and previous != record.listing_date
                ):
                    receipt["listing_date_revision"] = {
                        "previous_listing_date": previous.isoformat(),
                        "previous_valid_from": current.valid_from.isoformat(),
                        "previous_valid_to": current.valid_to.isoformat(),
                        **(
                            {"revised_valid_to": expiry.isoformat()}
                            if target_id
                            else {
                                "closed_valid_to": (day - timedelta(days=1)).isoformat()
                            }
                        ),
                    }
                elif not (
                    domain == "newlisting"
                    and current.valid_to == expiry
                    and (
                        target_id == current.group_id or record.instrument_type == "etf"
                    )
                ):
                    raise OfficialDataError(
                        f"closed {domain} period overlaps observation or conflicts with expiry"
                        f": {record.exchange} {record.symbol}"
                    )
            if current and current.group_id != target_id and current.valid_from == day:
                raise OfficialDataError(
                    f"same-day {domain} transition cannot preserve daily history"
                    f": {record.exchange} {record.symbol}"
                )
            # An expired bounded listing row is immutable evidence.  Re-observing
            # the same known event must not extend it into a second interval.
            # A date that puts the day back in a window after its period closed
            # (TPEx 6874's date flipping back, Issue #848) stops at this one
            # instrument: no period is reopened or rewritten, and the collect
            # records a warning and a data_quality row instead of failing.
            if (
                domain == "newlisting"
                and target_id
                and not current
                and history
                and history[-1].valid_to != expiry
            ):
                receipt["status"] = "unresolved_closed_history_conflict"
                receipt["closed_history"] = {
                    "valid_from": history[-1].valid_from.isoformat(),
                    "valid_to": history[-1].valid_to.isoformat(),
                    "previous_listing_date": previous.isoformat() if previous else None,
                }
                results[domain]["warnings"].append(
                    "newlisting membership not reopened"
                    f"{who}: listing date {record.listing_date.isoformat()} "
                    f"(before this collect "
                    f"{previous.isoformat() if previous else 'none'}) "
                    f"ends {expiry.isoformat()}, period closed on "
                    f"{history[-1].valid_to.isoformat()}"
                )
                _upsert_quality(
                    db,
                    "newlisting_membership",
                    f"{record.exchange}:{record.symbol}",
                    day,
                    "conflict",
                    ["group_membership"],
                    receipt,
                    source=capture.source,
                )
                continue
            plans.append(
                (
                    domain,
                    instrument,
                    day,
                    target_id,
                    name,
                    group_type,
                    group,
                    current,
                    expiry,
                    expected_source,
                    receipt,
                )
            )

    for (
        domain,
        instrument,
        day,
        target_id,
        name,
        group_type,
        group,
        current,
        expiry,
        source,
        receipt,
    ) in plans:
        revised = "listing_date_revision" in receipt
        if revised and target_id:
            current.valid_to = expiry
            receipt["action"] = "expiry_listing_date_revised"
            continue
        if current and current.group_id == target_id and not revised:
            if domain == "newlisting" and current.valid_to is None:
                current.valid_to = expiry
                receipt["action"] = "legacy_window_cap"
                receipt["historical_limit"] = (
                    "existing_start_retained_not_validated_as_point_in_time"
                )
            continue
        if current:
            current.valid_to = day - timedelta(days=1)
            receipt["action"] = "closed_at_observation"
            if revised:
                receipt["action"] = "closed_listing_date_revised"
            elif domain == "newlisting" and expiry is not None and day > expiry:
                receipt["action"] = "legacy_forward_close"
                receipt["historical_limit"] = (
                    "past_out_of_window_membership_retained_not_rewritten"
                )
        if not target_id:
            continue
        group = group or db.get(ThemeGroup, target_id)
        if group is None:
            db.add(
                ThemeGroup(
                    id=target_id,
                    name=name,
                    group_type=group_type,
                    definition_version="official-v1",
                    source=official,
                    active=True,
                    display_name_zh=(
                        _ETF_CATEGORY_NAMES_ZH.get(
                            name.split("·", 1)[-1].strip(),
                            f"ETF 分類：{name.split('·', 1)[-1].strip()}",
                        )
                        if domain == "etf"
                        else "新上市標的"
                    ),
                    display_description_zh=(
                        "依官方來源文字、代號與名稱推定的本地 ETF 分類。"
                        if domain == "etf"
                        else "依觀測到的上市日期建立至第 60 日的短期觀察族群。"
                    ),
                    display_category="ETF" if domain == "etf" else "新上市",
                    name_source="local heuristic from official universe"
                    if domain == "etf"
                    else "TWSE/TPEx official listing date",
                    name_status="inferred" if domain == "etf" else "official",
                )
            )
            db.flush()
        db.add(
            GroupMembership(
                group_id=target_id,
                instrument_id=instrument.id,
                valid_from=day,
                valid_to=expiry if domain == "newlisting" else None,
                role="member",
                confidence=1.0,
                source=source,
            )
        )
        receipt["action"] = "transitioned" if current else "opened"
        db.flush()
    for result in results.values():
        result["skipped_count"] = sum(
            r["status"] == "skipped_after_score_date" for r in result["observations"]
        )
        result["unresolved_count"] = sum(
            r["status"].startswith("unresolved_") for r in result["observations"]
        )
        result["status"] = (
            "partial"
            if result["skipped_count"] or result["unresolved_count"]
            else "observed"
        )
    return results


def _ensure_official_groups(
    db: Session,
    records: Iterable[InstrumentRecord],
    instruments: dict[tuple[str, str], Instrument],
    start_date: date,
    score_date: date,
    *,
    payloads: Iterable[FetchedPayload],
    observed_now: datetime,
    run_id: int | None = None,
    previous_listing_dates: dict[int, date | None] | None = None,
) -> dict[str, Any]:
    """Atomically project independently scoped industry, ETF and listing evidence.

    begin_nested flushes the caller's pending instrument/bar writes before the
    savepoint; the collector's outer rollback still owns those earlier writes.
    Membership/group mutations made here are rolled back even for direct callers.
    """
    del start_date  # Requested history is never an observation timestamp.
    records, captures = list(records), list(payloads)
    connection = db.connection()
    if (
        connection.dialect.name == "sqlite"
        and not connection.connection.driver_connection.in_transaction
    ):
        # sqlite3 legacy mode does not BEGIN for SELECT or SAVEPOINT.  Without
        # a physical outer transaction, RELEASE would commit this helper's
        # changes even when the caller subsequently rolls back its Session.
        connection.exec_driver_sql("BEGIN")
    with db.begin_nested():
        result = _industry_observations(
            db, records, instruments, captures, score_date, observed_now, run_id
        )
        result.update(
            _nonindustry_observations(
                db,
                records,
                instruments,
                captures,
                score_date,
                observed_now,
                run_id,
                previous_listing_dates,
            )
        )
        db.flush()
    return result


# ---- instrument lifecycle (Issue #212) ----

UNIVERSE_ENDPOINTS = {
    "TWSE": (TWSE_LISTED_ENDPOINT, TWSE_ETF_ENDPOINT, TWSE_NEW_LISTING_ENDPOINT),
    "TPEx": (TPEX_LISTED_ENDPOINT, TPEX_ETF_ENDPOINT),
}
OTHER_EXCHANGE = {"TWSE": "TPEx", "TPEx": "TWSE"}
LISTED_INSTRUMENT_TYPES = ("stock", "ipo", "etf")
# A sync that would close more than this share of one exchange's active
# instruments (at least STATUS_SYNC_MIN_LIMIT) is not applied: an incomplete
# official list must not delist the market.  The skip is a non-core warning
# plus a data_quality row the watchdog reports (docs/ops/WATCHDOG.md).
STATUS_SYNC_MAX_SHARE = 0.05
STATUS_SYNC_MIN_LIMIT = 5
STATUS_SYNC_VERSION = "instrument-status-v1"
# A listed instrument with no row in the stored quote tables of this many
# sessions is presumed dormant (suspended or about to be delisted).
DORMANT_SESSIONS = 60
# The pre-rwd TWSE all-security report, still present in older captures.
TWSE_LEGACY_DAILY_HISTORY_ENDPOINT = "https://www.twse.com.tw/exchangeReport/MI_INDEX"
QUOTE_TABLE_ENDPOINTS = {
    # The current session's table is the OpenAPI one (Issue #579); every row
    # of either table is a listed code, traded or not.
    "TPEx": RawPayload.endpoint.in_((TPEX_HISTORY_API, TPEX_DAILY_ENDPOINT)),
    "TWSE": RawPayload.endpoint.startswith(TWSE_DAILY_HISTORY_ENDPOINT + "?")
    | RawPayload.endpoint.startswith(TWSE_LEGACY_DAILY_HISTORY_ENDPOINT + "?"),
}
TAIPEI = timezone(timedelta(hours=8))


def stored_instrument(db: Session, exchange: str, symbol: str) -> Instrument | None:
    return db.scalar(
        select(Instrument).where(
            Instrument.market == "TW",
            Instrument.exchange == exchange,
            Instrument.symbol == symbol,
        )
    )


def note_unmatched_bar(
    unmatched: dict[tuple[str, str], dict[str, Any]],
    record: BarRecord,
    raw_payload_id: int | None,
    name: str | None = None,
) -> None:
    entry = unmatched.setdefault(
        (record.exchange, record.symbol),
        {
            "exchange": record.exchange,
            "symbol": record.symbol,
            "name": name,
            "source": record.source,
            "trading_dates": set(),
            "raw_payload_ids": set(),
        },
    )
    entry["trading_dates"].add(record.trading_date)
    if raw_payload_id is not None:
        entry["raw_payload_ids"].add(raw_payload_id)


def record_unmatched_bars(
    db: Session, unmatched: dict[tuple[str, str], dict[str, Any]], as_of: date
) -> list[dict[str, Any]]:
    """Record official quote rows that have no instrument, one row per code."""

    summary = []
    for (exchange, symbol), entry in sorted(unmatched.items()):
        dates = sorted(entry["trading_dates"])
        checks = {
            "reason": "no_instrument_in_official_master_or_database",
            "exchange": exchange,
            "symbol": symbol,
            "name": entry["name"],
            "source": entry["source"],
            "trading_dates": [item.isoformat() for item in dates],
            "raw_payload_ids": sorted(entry["raw_payload_ids"]),
        }
        _upsert_quality(
            db,
            "unmatched_bar",
            f"{exchange}:{symbol}",
            as_of,
            "missing",
            ["instrument"],
            checks,
            source=exchange.lower(),
        )
        summary.append(
            {
                "exchange": exchange,
                "symbol": symbol,
                "first_date": dates[0].isoformat(),
                "last_date": dates[-1].isoformat(),
                "rows": len(dates),
            }
        )
    return summary


def _quote_names(payload: Any) -> dict[str, str]:
    """Code -> name of an official quote table (instrument_repair._names' rule)."""

    from .sources import _rows, _text

    tables = payload.get("tables") if isinstance(payload, dict) else None
    rows = (
        [row for table in tables if isinstance(table, dict) for row in _rows(table)]
        if isinstance(tables, list)
        else _rows(payload)
    )
    names = {}
    for row in rows:
        code = _text(row, "證券代號", "代號", "SecuritiesCompanyCode", "Code")
        name = _text(row, "證券名稱", "名稱", "CompanyName", "Name")
        if code and name:
            names[code] = name
    return names


def create_history_instrument(
    db: Session,
    record: BarRecord,
    payload: Any,
    raw_payload_id: int | None,
    created: list[dict[str, Any]],
) -> Instrument:
    """The instrument of a quote code a research history has none for (Issue #692).

    Only with ``STOCK_HISTORY_CREATE_UNMATCHED=1`` (app.history_settings): a
    research database backfilled to 2004 meets the companies that left the
    lists long before it was built, and recording an ``unmatched_bar`` row per
    code per batch would add millions of rows while dropping their bars.  The
    rules are ``instruments repair --include-delisted``'s: the name is the
    quote table's, the type ``etf`` for an ETF code, else ``stock``; the status
    ``transferred`` when the other exchange has an instrument of the code
    (it moved), else ``delisted`` (every currently listed code is already an
    instrument).  One ``instrument_status`` data_quality row per instrument
    keeps the evidence.  A recycled code (a later company given the same
    code) cannot be told apart here; docs/ops/RESEARCH_DB.md says so.
    """

    from .sources import is_etf_code, normalize_etf_category

    name = _quote_names(payload).get(record.symbol) if payload is not None else None
    moved = stored_instrument(db, OTHER_EXCHANGE[record.exchange], record.symbol)
    instrument_type = "etf" if is_etf_code(record.symbol) else "stock"
    status = "transferred" if moved is not None else "delisted"
    instrument = Instrument(
        market="TW",
        exchange=record.exchange,
        symbol=record.symbol,
        name=name or record.symbol,
        instrument_type=instrument_type,
        etf_category=normalize_etf_category(None, symbol=record.symbol, name=name or "")
        if instrument_type == "etf"
        else None,
        status=status,
        is_watchlisted=False,
    )
    db.add(instrument)
    db.flush()
    item = {
        "exchange": record.exchange,
        "symbol": record.symbol,
        "name": name,
        "instrument_type": instrument_type,
        "status": status,
        "first_quote_date": record.trading_date.isoformat(),
        "raw_payload_id": raw_payload_id,
    }
    _upsert_quality(
        db,
        "instrument_status",
        f"{record.exchange}:{record.symbol}",
        record.trading_date,
        status,
        [],
        {
            **item,
            "previous_status": None,
            "created_from": "research history quote row (STOCK_HISTORY_CREATE_UNMATCHED)",
            "reason": "listed_on_other_exchange"
            if moved is not None
            else "absent_from_stored_instruments",
        },
        source=record.exchange.lower(),
    )
    created.append(item)
    return instrument


def universe_evidence(
    captures: Iterable[FetchedPayload],
    raw_payload_id: Callable[[FetchedPayload], int | None],
) -> dict[str, dict[str, Any]]:
    """Per exchange, the official list captures a status sync relies on.

    An exchange is left out unless every list its universe is built from was
    captured.  Its observed date is the Asia/Taipei date of the issuer-master
    capture: the lists describe the day they were fetched.
    """

    by_endpoint = {(item.source, item.endpoint): item for item in captures}
    evidence: dict[str, dict[str, Any]] = {}
    for exchange, endpoints in UNIVERSE_ENDPOINTS.items():
        found = [by_endpoint.get((exchange.lower(), item)) for item in endpoints]
        if not all(found):
            continue
        captured = found[0].collected_at
        if captured.tzinfo is None:
            captured = captured.replace(tzinfo=timezone.utc)
        evidence[exchange] = {
            "observed_date": captured.astimezone(TAIPEI).date(),
            "captures": [
                {
                    "endpoint": item.endpoint,
                    "sha256": item.sha256,
                    "raw_payload_id": raw_payload_id(item),
                }
                for item in found
            ],
        }
    return evidence


def _quote_row_codes(payload: Any) -> set[str]:
    """Every code with a row in an official daily quote table, traded or not."""

    tables = payload.get("tables") if isinstance(payload, dict) else None
    rows = (
        [row for table in tables if isinstance(table, dict) for row in _rows(table)]
        if isinstance(tables, list)
        else _rows(payload)
    )
    return {
        code
        for row in rows
        if (code := _text(row, "證券代號", "代號", "SecuritiesCompanyCode", "Code"))
    }


def _quote_sessions(db: Session, observed: date) -> list[date]:
    """The latest DORMANT_SESSIONS TAIEX sessions up to ``observed``.

    Not before ``SESSION_BASIS_START``: the earlier TAIEX rows are index
    history (Issue #563), days no stock has a quote for.
    """

    benchmark = _benchmark_instrument(db)
    if benchmark is None:
        return []
    return sorted(
        db.scalars(
            select(MarketBar.trading_date)
            .where(
                MarketBar.instrument_id == benchmark.id,
                MarketBar.trading_date >= SESSION_BASIS_START,
                MarketBar.trading_date <= observed,
            )
            .order_by(MarketBar.trading_date.desc())
            .limit(DORMANT_SESSIONS)
        ).all()
    )


def _stored_quote_rows(
    db: Session,
    exchange: str,
    sessions: list[date],
    unreadable: list[int] | None = None,
) -> tuple[set[str], list[int]] | None:
    """Codes with a row in the stored quote table of any session, or None.

    None when a session has no stored, date-checked quote table: the absence
    of a row is then not proven. The id of each capture whose file cannot be
    read or is not the session's table goes into UNREADABLE (#342), so the
    summary says why a check was unverifiable instead of skipping it silently.
    """

    wanted = {day.isoformat() for day in sessions}
    found: dict[str, tuple[set[str], int]] = {}
    for raw in db.scalars(
        select(RawPayload)
        .where(
            RawPayload.source == exchange.lower(),
            QUOTE_TABLE_ENDPOINTS[exchange],
            func.substr(RawPayload.data_as_of, 1, 10).in_(wanted),
        )
        .order_by(RawPayload.collected_at.desc(), RawPayload.id.desc())
    ):
        day = str(raw.data_as_of)[:10]
        if day in found or not raw.payload_path:
            continue
        try:
            payload = json.loads(read_raw_bytes(raw.payload_path))
            _require_reported_date(payload, date.fromisoformat(day), raw.endpoint)
        except (OSError, ValueError, OfficialDataError):
            if unreadable is not None:
                unreadable.append(raw.id)
            continue
        found[day] = (_quote_row_codes(payload), raw.id)
    if set(found) != wanted:
        return None
    codes = set().union(*(item[0] for item in found.values()))
    return codes, sorted(item[1] for item in found.values())


def plan_instrument_status(
    db: Session,
    records: Iterable[InstrumentRecord],
    evidence: dict[str, dict[str, Any]],
    *,
    max_share: float = STATUS_SYNC_MAX_SHARE,
) -> dict[str, Any]:
    """Which instruments the official lists or quote tables say are gone; no writes.

    A current (or dormant) stock, IPO or ETF absent from its exchange's lists
    is ``transferred`` when the other exchange lists the same code, otherwise
    ``delisted``; its open memberships close the day before the new listing (a
    transfer with a known listing date) or the day before the observation.
    An absent one whose code still has a row in the exchange's latest stored
    quote table is still traded and keeps its status (Issue #393: a bond ETF
    being wound up left the ETF list while it traded for weeks); without that
    table the lists decide.
    A listed one whose code has no row in any stored quote table of the last
    DORMANT_SESSIONS sessions is presumed ``dormant``; ``collect`` makes it
    active again when a quote row returns.
    """

    universe = {(record.exchange, record.symbol): record for record in records}
    exchanges: dict[str, dict[str, Any]] = {}
    changes: list[dict[str, Any]] = []
    for exchange, proof in sorted(evidence.items()):
        observed = proof["observed_date"]
        current = db.scalars(
            select(Instrument)
            .where(
                Instrument.market == "TW",
                Instrument.exchange == exchange,
                Instrument.status.in_(("active", "dormant")),
                Instrument.instrument_type.in_(LISTED_INSTRUMENT_TYPES),
            )
            .order_by(Instrument.symbol, Instrument.id)
        ).all()
        active = [item for item in current if item.status == "active"]
        absent = [item for item in current if (exchange, item.symbol) not in universe]
        dormant: list[Instrument] = []
        unreadable: list[int] = []
        sessions = _quote_sessions(db, observed)
        dormancy: dict[str, Any] = {"status": "not_checked"}
        if len(sessions) < DORMANT_SESSIONS:
            dormancy["reason"] = f"{len(sessions)} stored sessions"
        else:
            last_bars = dict(
                db.execute(
                    select(MarketBar.instrument_id, func.max(MarketBar.trading_date))
                    .join(Instrument, Instrument.id == MarketBar.instrument_id)
                    .where(
                        Instrument.exchange == exchange,
                        Instrument.status == "active",
                    )
                    .group_by(MarketBar.instrument_id)
                ).all()
            )
            quiet = [
                item
                for item in active
                if (exchange, item.symbol) in universe
                and (last_bars.get(item.id) is None or last_bars[item.id] < sessions[0])
            ]
            rows = (
                _stored_quote_rows(db, exchange, sessions, unreadable)
                if quiet
                else None
            )
            if rows is not None:
                codes, raw_ids = rows
                dormant = [item for item in quiet if item.symbol not in codes]
                dormancy = {
                    "status": "checked",
                    "presumption": f"no quote row in the last {DORMANT_SESSIONS} sessions",
                    "sessions": [sessions[0].isoformat(), sessions[-1].isoformat()],
                    "raw_payload_ids": raw_ids,
                    "last_bars": {
                        item.symbol: _iso(last_bars.get(item.id)) for item in dormant
                    },
                }
            elif quiet:
                dormancy = {
                    "status": "unverifiable",
                    "reason": "unreadable quote table"
                    if unreadable
                    else "missing quote table",
                }
            else:
                dormancy = {"status": "checked", "reason": "no quiet instrument"}
        # A dormant code back in the latest quote table, traded or not.
        revived: list[Instrument] = []
        resting = [
            item
            for item in current
            if item.status == "dormant" and (exchange, item.symbol) in universe
        ]
        latest = (
            _stored_quote_rows(db, exchange, sessions[-1:], unreadable)
            if (resting or absent) and sessions
            else None
        )
        if latest is not None:
            revived = [item for item in resting if item.symbol in latest[0]]
        # Absent from the lists but still quoted: not gone yet.
        quoted = (
            [item for item in absent if item.symbol in latest[0]]
            if latest is not None
            else []
        )
        absent = [item for item in absent if item not in quoted]
        quote_check: dict[str, Any] = (
            {"status": "not_needed"}
            if not (absent or quoted)
            else {
                "status": "checked",
                "session": sessions[-1].isoformat(),
                "raw_payload_ids": latest[1],
            }
            if latest is not None
            else {
                "status": "unverifiable",
                "reason": "unreadable quote table"
                if unreadable
                else "missing quote table",
            }
        )
        planned = len(absent) + len(dormant)
        limit = max(STATUS_SYNC_MIN_LIMIT, int(len(active) * max_share))
        exchanges[exchange] = {
            "observed_date": observed,
            "active": len(active),
            "absent": len(absent),
            "dormant": len(dormant),
            "limit": limit,
            "status": "skipped" if planned > limit else "applied",
            "absent_symbols": [item.symbol for item in absent][:50],
            "dormant_symbols": [item.symbol for item in dormant][:50],
            "revived_symbols": [item.symbol for item in revived][:50],
            "quoted_absent_symbols": [item.symbol for item in quoted][:50],
            "quote_check": quote_check,
            # Stored quote tables whose file could not be read (#342): a count, and the
            # first ids, so a missing raw/ shows in the run summary.
            "unreadable_quote_tables": len(set(unreadable)),
            "unreadable_raw_payload_ids": sorted(set(unreadable))[:20],
            "captures": proof["captures"],
            "dormancy": dormancy,
        }
        if planned > limit:
            continue
        for instrument in revived:
            changes.append(
                {
                    "instrument": instrument,
                    "status": "active",
                    "reason": "quote_row_returned",
                    "observed_date": observed,
                    "close_day": observed - timedelta(days=1),
                    "moved_to": None,
                    "memberships": [],
                }
            )
        for instrument in absent + dormant:
            moved_to = None
            if instrument in dormant:
                status = "dormant"
                reason = f"presumed: no quote row in {DORMANT_SESSIONS} sessions"
            else:
                moved_to = universe.get((OTHER_EXCHANGE[exchange], instrument.symbol))
                status, reason = (
                    ("transferred", "listed_on_other_exchange")
                    if moved_to
                    else ("delisted", "absent_from_official_lists")
                )
            close_day = observed - timedelta(days=1)
            if (
                moved_to is not None
                and moved_to.listing_date is not None
                and moved_to.listing_date <= observed
            ):
                close_day = moved_to.listing_date - timedelta(days=1)
            memberships = db.scalars(
                select(GroupMembership)
                .where(
                    GroupMembership.instrument_id == instrument.id,
                    GroupMembership.valid_to.is_(None)
                    | (GroupMembership.valid_to > close_day),
                )
                .order_by(GroupMembership.id)
            ).all()
            changes.append(
                {
                    "instrument": instrument,
                    "status": status,
                    "reason": reason,
                    "observed_date": observed,
                    "close_day": close_day,
                    "moved_to": moved_to,
                    "memberships": memberships,
                }
            )
    return {"exchanges": exchanges, "changes": changes}


def reactivate_dormant(db: Session, instrument: Instrument, record: BarRecord) -> None:
    """A dormant instrument with a quote row after it went dormant is current again.

    A backfilled row from before the dormancy observation (or, without one,
    not after the last stored bar) says nothing about today and changes
    nothing.
    """

    since = db.scalar(
        select(func.max(DataQuality.as_of_date)).where(
            DataQuality.entity_type == "instrument_status",
            DataQuality.entity_key == f"{instrument.exchange}:{instrument.symbol}",
            DataQuality.status == "dormant",
        )
    ) or db.scalar(
        select(func.max(MarketBar.trading_date)).where(
            MarketBar.instrument_id == instrument.id
        )
    )
    if since is not None and record.trading_date <= since:
        return
    instrument.status = "active"
    _upsert_quality(
        db,
        "instrument_status",
        f"{instrument.exchange}:{instrument.symbol}",
        record.trading_date,
        "active",
        [],
        {
            "version": STATUS_SYNC_VERSION,
            "exchange": instrument.exchange,
            "symbol": instrument.symbol,
            "previous_status": "dormant",
            "status": "active",
            "reason": "quote_row_returned",
            "trading_date": record.trading_date.isoformat(),
            "source": record.source,
        },
        source=instrument.exchange.lower(),
    )


def _iso(value: date | None) -> str | None:
    return value.isoformat() if value else None


def apply_instrument_status(db: Session, plan: dict[str, Any]) -> dict[str, Any]:
    """Write a status plan: status, membership ends and data_quality evidence.

    Memberships are closed, never deleted; an end before a row's start is
    clamped to the start so no period is inverted.
    """

    receipts = []
    for change in plan["changes"]:
        instrument = change["instrument"]
        moved_to = change["moved_to"]
        closed = []
        for membership in change["memberships"]:
            new_end = max(change["close_day"], membership.valid_from)
            closed.append(
                {
                    "membership_id": membership.id,
                    "group_id": membership.group_id,
                    "valid_from": _iso(membership.valid_from),
                    "old_valid_to": _iso(membership.valid_to),
                    "new_valid_to": _iso(new_end),
                }
            )
            membership.valid_to = new_end
        receipt = {
            "version": STATUS_SYNC_VERSION,
            "exchange": instrument.exchange,
            "symbol": instrument.symbol,
            "name": instrument.name,
            "previous_status": instrument.status,
            "status": change["status"],
            "reason": change["reason"],
            "observed_date": _iso(change["observed_date"]),
            "close_day": _iso(change["close_day"]),
            "moved_to": {
                "exchange": moved_to.exchange,
                "listing_date": _iso(moved_to.listing_date),
            }
            if moved_to
            else None,
            "closed_memberships": closed,
            "evidence": plan["exchanges"][instrument.exchange]["captures"],
            "presumption": plan["exchanges"][instrument.exchange]["dormancy"]
            if change["status"] == "dormant"
            else None,
        }
        instrument.status = change["status"]
        _upsert_quality(
            db,
            "instrument_status",
            f"{instrument.exchange}:{instrument.symbol}",
            change["observed_date"],
            change["status"],
            [],
            receipt,
            source=instrument.exchange.lower(),
        )
        receipts.append(receipt)
    warnings = []
    exchanges = {}
    for exchange, item in plan["exchanges"].items():
        exchanges[exchange] = {
            **item,
            "observed_date": _iso(item["observed_date"]),
            "changes": sum(receipt["exchange"] == exchange for receipt in receipts),
        }
        skipped = item["status"] == "skipped"
        if skipped:
            warnings.append(
                f"instrument status sync skipped for {exchange}: "
                f"{item['absent'] + item['dormant']} of {item['active']} active "
                f"instruments would change ({item['absent']} absent from the "
                f"official lists, {item['dormant']} without a quote row for "
                f"{DORMANT_SESSIONS} sessions; limit {item['limit']})"
            )
        _upsert_quality(
            db,
            "instrument_status_sync",
            exchange,
            item["observed_date"],
            item["status"],
            ["instrument_status"] if skipped else [],
            exchanges[exchange],
            source=exchange.lower(),
        )
    db.flush()
    return {
        "version": STATUS_SYNC_VERSION,
        "exchanges": exchanges,
        "changes": receipts,
        "warnings": warnings,
    }


def _upsert_quality(
    db: Session,
    entity_type: str,
    entity_key: str,
    as_of_date: date,
    status: str,
    missing_fields: list[str],
    checks: dict[str, Any],
    source: str | None = None,
) -> None:
    row = db.scalar(
        select(DataQuality).where(
            DataQuality.entity_type == entity_type,
            DataQuality.entity_key == entity_key,
            DataQuality.as_of_date == as_of_date,
        )
    )
    if not row:
        row = DataQuality(
            entity_type=entity_type,
            entity_key=entity_key,
            as_of_date=as_of_date,
        )
        db.add(row)
    row.status = status
    row.missing_fields_json = missing_fields
    row.checks_json = checks
    row.source = source
    row.checked_at = utcnow()


def _next_collected_date(db: Session, as_of_date: date) -> date | None:
    """The first date after ``as_of_date`` a collect already recorded (#1442).

    Every collect that writes ``instrument`` rows also writes its
    ``ingestion_run`` quality row for its date; a failed one writes neither.
    """

    return db.scalar(
        select(func.min(DataQuality.as_of_date)).where(
            DataQuality.entity_type == "ingestion_run",
            DataQuality.as_of_date > as_of_date,
            DataQuality.status != "failed",
        )
    )


def _record_instrument_quality(
    db: Session,
    entity_key: str,
    as_of_date: date,
    status: str,
    missing_fields: list[str],
    checks: dict[str, Any],
    source: str | None,
    *,
    next_collected: date | None | bool = True,
) -> bool:
    """Write an ``instrument`` quality row only when the state changes (#1442).

    Readers take the newest row on or before a date (``app.decision``,
    ``app.api`` stock detail), so a row stands for its date and every later
    date until the next row.  A day whose status, missing fields and source
    equal that row's adds nothing: no row is written and False is returned.
    ``checks`` (the collect's ``backfill_start``) is not part of the state; the
    kept row's ``checks`` and ``checked_at`` are those of the day the state
    began.  A row already on ``as_of_date`` (a re-run of the date) is updated
    in place, as ``_upsert_quality`` does.

    A write that changes what ``as_of_date`` reads would also change the later
    dates the row stands for.  When a collect already recorded a later date
    (``next_collected``: the catch-up of an older date, a re-run) and this key
    has no row from that date on, that date gets a row with the state it read
    before the write, so it and the dates after it read what they read
    before.  ``next_collected`` is looked up when left True; a caller writing
    many keys of one date passes it once (``_next_collected_date``).
    """

    previous = db.scalar(
        select(DataQuality)
        .where(
            DataQuality.entity_type == "instrument",
            DataQuality.entity_key == entity_key,
            DataQuality.as_of_date <= as_of_date,
        )
        .order_by(desc(DataQuality.as_of_date), desc(DataQuality.id))
        .limit(1)
    )
    read_before = (
        None
        if previous is None
        else (
            previous.status,
            list(previous.missing_fields_json or []),
            previous.source,
            previous.checks_json,
        )
    )
    state = (status, list(missing_fields), source)
    if (
        read_before is not None
        and previous.as_of_date != as_of_date
        and read_before[:3] == state
    ):
        return False
    _upsert_quality(
        db,
        "instrument",
        entity_key,
        as_of_date,
        status,
        missing_fields,
        checks,
        source=source,
    )
    if read_before is None or read_before[:3] == state:
        return True
    if next_collected is True:
        next_collected = _next_collected_date(db, as_of_date)
    if not next_collected:
        return True
    later = db.scalar(
        select(func.min(DataQuality.as_of_date)).where(
            DataQuality.entity_type == "instrument",
            DataQuality.entity_key == entity_key,
            DataQuality.as_of_date > as_of_date,
        )
    )
    if later is None or later > next_collected:
        before_status, before_missing, before_source, before_checks = read_before
        _upsert_quality(
            db,
            "instrument",
            entity_key,
            next_collected,
            before_status,
            before_missing,
            before_checks,
            source=before_source,
        )
    return True


def _official_start_date(end_date: date, months_back: int) -> date:
    if (
        not isinstance(months_back, int)
        or isinstance(months_back, bool)
        or not 0 <= months_back <= 3
    ):
        raise ValueError("months_back must be an integer between 0 and 3")
    start = end_date - timedelta(days=30 * months_back)
    if (end_date - start).days > OFFICIAL_MAX_BACKFILL_DAYS:
        raise ValueError("official backfill exceeds the three-month limit")
    return start


def _json_safe(values: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            key: (value.isoformat() if isinstance(value, (date, datetime)) else value)
            for key, value in item.items()
        }
        for item in values
    ]


# Warnings from sources the daily analysis does not depend on: MOPS material
# events and EPS, the TPEx suspension announcement/history feeds (events
# only; they never set bar flags), the display-only market summaries (the
# TWSE MI_INDEX summary tables and the TPEx highlight, Issue #275), the TPEx
# emerging roster (names for AI news candidates only, Issue #512), the
# display-only monthly revenue snapshots (Issue #530), a skipped instrument
# status sync (the watchdog reports it), a TPEx OpenAPI table that was not
# used or lacks a 管理股票 (Issue #579: the website report was read instead,
# or the source is kept and the gap is only reported), the capital
# reduction stops of trading (Issue #582) and the factors written from them
# (Issue #1347: a stop's prices may come later; until then no factor) and the TPEx
# announced ex-rights table (Issue #1942, a warning of the page only).  Every other
# warning, including any not matched here, concerns OHLCV, the TAIEX baseline,
# the holiday calendar or chips, and keeps the collect partial.
NONCORE_WARNING_PATTERN = re.compile(
    r"^((TWSE|TPEx) (MOPS events|MOPS fundamentals|suspension feed|suspension history"
    r"|market summary|emerging issuers|monthly revenue|announced ex-rights) unavailable"
    r"|(TWSE|TPEx) trading halts "
    r"|capital reduction factors "
    r"|MOPS event list unavailable"
    r"|index bars "
    r"|futures bars "
    r"|us index bars "
    r"|instrument status sync skipped"
    r"|newlisting membership not reopened"
    r"|TPEx OpenAPI )"
)


def store_reduction_factors(
    db: Session, score_date: date, warnings: list[str]
) -> dict[str, Any]:
    """collect's capital reduction factor step (worker.reduction_factors, #1347).

    Runs after ``trading_halts`` is stored, over every stop.  Non-core: a
    failure rolls back only this step (warning ``capital reduction factors
    unavailable``); a stop resumed in the collect window without both official
    prices is a warning too.
    """

    # worker.reduction_factors imports worker modules that import this one.
    from worker.reduction_factors import resumed_warnings, sync_reduction_factors

    try:
        with db.begin_nested():
            result = sync_reduction_factors(db, as_of=score_date)
    except Exception as exc:
        warnings.append(
            f"capital reduction factors unavailable: {type(exc).__name__}: {exc}"
        )
        return {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}
    warnings.extend(resumed_warnings(result, score_date))
    # The full lists stay in the step's own run; collect keeps the counts.
    return {
        key: value
        for key, value in result.items()
        if key not in ("without_reference", "affected")
    }


def store_collect_index_bars(
    db: Session,
    bars: list[Any],
    raw_id: Callable[[str | None], int | None],
    warnings: list[str],
    *,
    force: bool = False,
) -> dict[str, Any]:
    """collect's index daily K step (worker.index_bars, Issue #552).

    Runs after the TAIEX close row of the day is written, so the day is
    upgraded in place.  Non-core: a failure rolls back only this step and
    becomes a warning.
    """

    if not bars:
        return {}
    try:
        with db.begin_nested():
            result = store_index_bars(db, bars, raw_id, force=force)
    except Exception as exc:
        warnings.append(
            f"index bars unavailable for collect: {type(exc).__name__}: {exc}"
        )
        return {"failed": len(bars)}
    warnings.extend(warnings_for(result))
    # Strings and numbers only (dates as ISO strings).
    return result.metadata()


def store_collect_futures_bars(
    db: Session,
    bars: list[Any],
    raw_id: Callable[[str | None], int | None],
    warnings: list[str],
    *,
    force: bool = False,
    current_sessions: Iterable[date] = (),
) -> dict[str, Any]:
    """collect's TX near-month step (worker.futures_bars, #552, #586); non-core.

    A bar is of the session the report holds, which may be before the collect
    day.  It is written only for a verified session
    (``app.coverage.verified_taiex_sessions``, plus ``current_sessions``: the
    TAIEX days this collect itself wrote, whose run is still running); a
    session another source already stored is kept (``store_futures_bars``).
    """

    if not bars:
        return {}
    days = sorted({bar.trading_date for bar in bars})
    try:
        verified = set(verified_taiex_sessions(db, days[0], days[-1]))
    except Exception as exc:
        warnings.append(
            f"futures bars unavailable for collect: {type(exc).__name__}: {exc}"
        )
        return {"failed": len(bars)}
    verified.update(current_sessions)
    unverified = sorted(
        bar.trading_date.isoformat() for bar in bars if bar.trading_date not in verified
    )
    for day in unverified:
        warnings.append(f"futures bars skipped TAIFEX TX {day}: not a verified session")
    usable = [bar for bar in bars if bar.trading_date in verified]
    result = None
    if usable:
        try:
            with db.begin_nested():
                result = store_futures_bars(db, usable, raw_id, force=force)
        except Exception as exc:
            warnings.append(
                f"futures bars unavailable for collect: {type(exc).__name__}: {exc}"
            )
            return {"failed": len(usable), "unverified_dates": unverified}
        if result.conflicts:
            warnings.append(
                f"futures bars kept {len(result.conflicts)} stored TX session(s) that differ from the report"
            )
    metadata = result.metadata() if result is not None else {}
    return {
        **metadata,
        "report_dates": [day.isoformat() for day in days],
        "unverified_dates": unverified,
    }


def fill_collect_futures_gaps(
    db: Session,
    run: IngestionRun,
    get: Callable[..., Any] | None,
    score_date: date,
    *,
    enabled: bool,
) -> dict[str, Any]:
    """After a snapshot collect: fill the recent TX gaps (worker.futures_history, #586).

    Runs once the collect is committed, as its own ``futures_bar_backfill``
    run; its summary is added to the collect run's metadata
    (``futures_gap_fill``).  Non-core: a failure is recorded there and never
    changes the collect's status.  No getter (an adapter on fixture feeds) or
    a collect that is not of a session asks nothing.
    """

    if not enabled or get is None:
        return {}
    from worker.futures_history import fill_recent_gaps

    try:
        result = fill_recent_gaps(db, before=score_date, get=get, trigger="collect")
    except Exception as exc:
        db.rollback()
        result = {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}
    try:
        stored = db.get(IngestionRun, run.id)
        if stored is not None:
            stored.metadata_json = {
                **(stored.metadata_json or {}),
                # Strings, numbers and lists of them only.
                "futures_gap_fill": result,
            }
            db.commit()
    except Exception as exc:
        db.rollback()
        result = {**result, "metadata_error": f"{type(exc).__name__}: {exc}"}
    return result


def taiwan_bar_dates(
    db: Session,
    start: date | None = None,
    end: date | None = None,
    *,
    after: date | None = None,
    limit: int | None = None,
) -> list[date]:
    """Dates with a bar of a Taiwan instrument, oldest first.

    ``start``/``end`` are inclusive, ``after`` exclusive; ``limit`` keeps the
    first dates.  A US index close (market ``US``, Issue #547) can fall on a
    day the Taiwan market was closed, so "any stored bar" is not a Taiwan
    session: the backtest's score dates and plan tracking's sessions both read
    this.  Nor is an index or TX row before the stock history
    (``SESSION_BASIS_START``, Issue #563): that history has no stocks to score.
    """

    query = (
        select(MarketBar.trading_date)
        .join(Instrument, Instrument.id == MarketBar.instrument_id)
        .where(
            Instrument.market == TAIWAN_MARKET,
            or_(
                MarketBar.trading_date >= SESSION_BASIS_START,
                Instrument.instrument_type.not_in(NON_SECURITY_TYPES),
            ),
        )
    )
    if start is not None:
        query = query.where(MarketBar.trading_date >= start)
    if end is not None:
        query = query.where(MarketBar.trading_date <= end)
    if after is not None:
        query = query.where(MarketBar.trading_date > after)
    query = query.distinct().order_by(MarketBar.trading_date)
    if limit is not None:
        query = query.limit(limit)
    return list(db.scalars(query).all())


def split_collect_warnings(warnings: Iterable[str]) -> tuple[list[str], list[str]]:
    """Return (core, noncore) warnings; only core warnings make a collect partial."""

    core: list[str] = []
    noncore: list[str] = []
    for warning in warnings:
        (noncore if NONCORE_WARNING_PATTERN.match(str(warning)) else core).append(
            str(warning)
        )
    return core, noncore


def _value_fill_groups(fills: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Group fill records by row kind, date, filled fields and capture."""

    groups: dict[tuple[Any, ...], list[str]] = defaultdict(list)
    for fill in fills:
        key = (
            fill["table"],
            fill["exchange"],
            fill["trading_date"],
            tuple(fill["fields"]),
            fill["raw_payload_id"],
        )
        groups[key].append(fill["symbol"])
    return [
        {
            "table": table,
            "exchange": exchange,
            "trading_date": trading_date,
            "fields": list(fields),
            "raw_payload_id": raw_payload_id,
            "symbols": sorted(symbols),
        }
        for (table, exchange, trading_date, fields, raw_payload_id), symbols in sorted(
            groups.items(), key=lambda item: tuple(str(part) for part in item[0])
        )
    ]


def _raw_id_for_digest(
    raw_ids: dict[tuple[str, str], int], digest: str | None
) -> int | None:
    if not digest:
        return None
    for (_source, payload_digest), raw_id in raw_ids.items():
        if payload_digest == digest:
            return raw_id
    return None


def collect(
    end_date: date | None = None,
    *,
    months_back: int = 0,
    adapter: OfficialMarketDataAdapter | None = None,
    force: bool = False,
    init_schema: bool = True,
) -> dict[str, Any]:
    """Run official TWSE/TPEx ingestion."""

    if init_schema:
        init_db()
    score_date = (
        end_date if end_date in OFFICIAL_WEEKEND_SESSIONS else latest_weekday(end_date)
    )
    # Decided before the fetch, so a run past midnight keeps its day (#838).
    today = taipei_today()
    current_lists = lists_are_current(score_date, today)
    start_date = _official_start_date(score_date, months_back)
    request_key = f"official-ohlcv:{start_date.isoformat()}:{score_date.isoformat()}"
    now = utcnow()
    with SessionLocal() as db:
        run = db.scalar(
            select(IngestionRun).where(IngestionRun.request_key == request_key)
        )
        stored_metadata = (run.metadata_json or {}) if run else {}
        # A market snapshot is not complete merely because security OHLCV
        # rows exist.  TAIEX is the verified-session baseline used by the
        # bounded backfill, so an older successful run without a TAIEX row
        # must be allowed to re-fetch rather than being hidden by the
        # idempotency shortcut.
        if (
            run
            and run.status == "success"
            and run.records > 0
            and int(stored_metadata.get("taiex_records", 0) or 0) > 0
            and not force
        ):
            stored_raw_payloads = (
                db.scalar(
                    select(func.count(RawPayload.id)).where(
                        RawPayload.ingestion_run_id == run.id
                    )
                )
                or 0
            )
            return {
                "status": "success",
                "date": score_date.isoformat(),
                "data_as_of": run.data_as_of,
                "records": run.records,
                "taiex_records": int(stored_metadata.get("taiex_records", 0) or 0),
                "chips": int(stored_metadata.get("chips", 0) or 0),
                "actions": int(stored_metadata.get("actions", 0) or 0),
                "events": int(stored_metadata.get("events", 0) or 0),
                "fundamentals": int(stored_metadata.get("fundamentals", 0) or 0),
                "raw_payloads": stored_raw_payloads,
                "run_id": run.id,
                "idempotent_reuse": True,
                "industry_membership_observations": stored_metadata.get(
                    "industry_membership_observations", {"status": "not_recorded"}
                ),
                "warnings": list(stored_metadata.get("warnings", []) or []),
                "core_warnings": split_collect_warnings(
                    stored_metadata.get("warnings", []) or []
                )[0],
                "noncore_warnings": split_collect_warnings(
                    stored_metadata.get("warnings", []) or []
                )[1],
                "notices": list(stored_metadata.get("notices", []) or []),
                "no_data_dates": list(stored_metadata.get("no_data_dates", []) or []),
            }
        if not run:
            run = IngestionRun(
                run_type="collect",
                source="official",
                run_date=score_date,
                status="running",
                records=0,
                request_key=request_key,
                started_at=now,
            )
            db.add(run)
            db.flush()
        else:
            run.run_type = "collect"
            run.source = "official"
            run.run_date = score_date
            run.status = "running"
            run.records = 0
            run.error = None
            run.started_at = now
            run.finished_at = None
        # Before any Event is written: whether every stored Event is projected,
        # so the end projects only what this collect touched (Issue #715).
        # Read before this commit, so no read transaction stays open while
        # the adapter fetches.
        news_checkpoint = projection_checkpoint(db)
        db.info[TOUCHED_EVENTS_KEY] = {}
        db.commit()
        batch: OfficialBatch | None = None
        active_adapter = adapter or OfficialMarketDataAdapter()
        raw_payload_count = 0
        try:
            batch = active_adapter.fetch(start_date, score_date)
            batch_no_data_dates = sorted(
                {
                    item
                    for item in (batch.no_data_dates or [])
                    if start_date <= item <= score_date
                }
            )
            if not batch.instruments or (not batch.bars and not batch_no_data_dates):
                raise OfficialDataError(
                    "official batch contained no instruments or OHLCV"
                )
            if not batch.payloads:
                raise OfficialDataError(
                    "official batch did not include raw payload captures"
                )
            raw_ids: dict[tuple[str, str], int] = {}
            stored_raw_ids: set[int] = set()
            for payload in batch.payloads:
                raw = _upsert_raw_payload(db, run, payload)
                raw_ids[(payload.source, payload.sha256)] = raw.id
                stored_raw_ids.add(raw.id)
            raw_payload_count = len(stored_raw_ids)
            # Commit captures before normalization.  If a later parser or
            # upsert fails, the exact source payloads and their run link remain
            # auditable instead of disappearing in the rollback.
            db.commit()
            instruments: dict[tuple[str, str], Instrument] = {}
            # The listing dates this collect is about to overwrite: the new
            # listing membership sync tells a revised official date from a
            # bad period by them (Issue #848).
            previous_listing_dates = {
                instrument_id: listing_date
                for instrument_id, listing_date in db.execute(
                    select(Instrument.id, Instrument.listing_date).where(
                        Instrument.market == "TW"
                    )
                )
            }
            newlisting_digests = {
                item.sha256
                for item in batch.payloads
                if item.endpoint == TWSE_NEW_LISTING_ENDPOINT
            }
            for record in batch.instruments:
                instruments[(record.exchange, record.symbol)] = (
                    _upsert_official_instrument(
                        db,
                        record,
                        current=current_lists,
                        left_lists=not current_lists
                        and left_the_lists(record, newlisting_digests, today),
                        observed=score_date,
                    )
                )
            normalized_bars = 0
            normalized_non_index_bars = 0
            normalized_index_bars = 0
            # This collect's TAIEX days: sessions for the TX step (Issue #586).
            taiex_dates: set[date] = set()
            normalized_chips = 0
            normalized_dates: list[date] = []
            normalized_instruments: set[tuple[str, str]] = set()
            value_conflicts: list[dict[str, Any]] = []
            value_fills: list[dict[str, Any]] = []
            value_revisions: list[dict[str, Any]] = []
            # A quote row whose code is not in today's lists still belongs to
            # a stored instrument (delisted, moved, or a list that lagged);
            # one with no instrument at all is recorded, not dropped.
            known: dict[tuple[str, str], Instrument | None] = dict(instruments)
            unmatched: dict[tuple[str, str], dict[str, Any]] = {}
            # A research history creates the instruments of codes that left
            # the lists before it was built (Issue #692); unset, never.
            create_unmatched = create_unmatched_instruments()
            history_instruments: list[dict[str, Any]] = []
            payload_by_digest = (
                {item.sha256: item.payload for item in batch.payloads}
                if create_unmatched
                else {}
            )
            for record in batch.bars:
                if not start_date <= record.trading_date <= score_date:
                    continue
                key = (record.exchange, record.symbol)
                if key not in known:
                    known[key] = stored_instrument(db, *key)
                instrument = known[key]
                if instrument is not None and instrument.status == "dormant":
                    reactivate_dormant(db, instrument, record)
                if not instrument and create_unmatched and record.symbol != "TAIEX":
                    instrument = known[key] = create_history_instrument(
                        db,
                        record,
                        payload_by_digest.get(record.payload_sha256),
                        _raw_id_for_digest(raw_ids, record.payload_sha256),
                        history_instruments,
                    )
                if not instrument:
                    note_unmatched_bar(
                        unmatched,
                        record,
                        _raw_id_for_digest(raw_ids, record.payload_sha256),
                    )
                    continue
                _upsert_official_bar(
                    db,
                    instrument,
                    record,
                    _raw_id_for_digest(raw_ids, record.payload_sha256),
                    overwrite=force,
                    conflicts=value_conflicts,
                    fills=value_fills,
                )
                normalized_bars += 1
                normalized_dates.append(record.trading_date)
                normalized_instruments.add((record.exchange, record.symbol))
                if instrument.instrument_type != "index":
                    normalized_non_index_bars += 1
                else:
                    normalized_index_bars += 1
                    if record.exchange == "TWSE" and record.symbol in {
                        "TAIEX",
                        "TWII",
                    }:
                        taiex_dates.add(record.trading_date)
            normalized_date_set = set(normalized_dates)
            verified_no_data_dates = sorted(
                item for item in batch_no_data_dates if item not in normalized_date_set
            )
            if (
                normalized_bars == 0 or normalized_non_index_bars == 0
            ) and not verified_no_data_dates:
                raise OfficialDataError(
                    "official payloads contained no normalized security OHLCV rows"
                )
            for chip in batch.chips:
                normalized_chips += int(
                    _upsert_official_chip(
                        db,
                        chip,
                        known,
                        _raw_id_for_digest(raw_ids, chip.payload_sha256),
                        margin_raw_payload_id=_raw_id_for_digest(
                            raw_ids, chip.margin_payload_sha256
                        ),
                        overwrite=force,
                        conflicts=value_conflicts,
                        fills=value_fills,
                        revisions=value_revisions,
                    )
                )
            for action in batch.actions:
                _upsert_action(
                    db,
                    action,
                    instruments,
                    _raw_id_for_digest(raw_ids, action.payload_sha256),
                )
            for fundamental in batch.fundamentals:
                _upsert_fundamental(
                    db,
                    fundamental,
                    instruments,
                    _raw_id_for_digest(raw_ids, fundamental.payload_sha256),
                )
            for event in batch.events:
                _upsert_event(
                    db,
                    event,
                    instruments,
                    _raw_id_for_digest(raw_ids, event.payload_sha256),
                )
            market_summaries = store_market_summaries(
                db,
                list(getattr(batch, "market_summaries", []) or []),
                lambda digest: _raw_id_for_digest(raw_ids, digest),
                batch.warnings,
                start=start_date,
                end=score_date,
                overwrite=force,
            )
            emerging_issuers = store_emerging_issuers(
                db,
                list(getattr(batch, "emerging_issuers", []) or []),
                lambda digest: _raw_id_for_digest(raw_ids, digest),
                batch.warnings,
            )
            # worker.monthly_revenue imports this module (its backfill stores
            # raw payloads here), so it is loaded when collect first runs.
            from worker.monthly_revenue import store_monthly_revenues

            monthly_revenues = store_monthly_revenues(
                db,
                list(getattr(batch, "monthly_revenues", []) or []),
                instruments,
                lambda digest: _raw_id_for_digest(raw_ids, digest),
                batch.warnings,
            )
            # worker.trading_halts imports this module too (Issue #582).
            from worker.trading_halts import store_trading_halts

            trading_halts = store_trading_halts(
                db,
                list(getattr(batch, "trading_halts", []) or []),
                list(getattr(batch, "trading_halt_windows", []) or []),
                instruments,
                lambda digest: _raw_id_for_digest(raw_ids, digest),
                batch.warnings,
            )
            reduction_factors = store_reduction_factors(db, score_date, batch.warnings)
            index_daily_bars = store_collect_index_bars(
                db,
                list(getattr(batch, "index_daily_bars", []) or []),
                lambda digest: _raw_id_for_digest(raw_ids, digest),
                batch.warnings,
                force=force,
            )
            futures_daily_bars = store_collect_futures_bars(
                db,
                list(getattr(batch, "futures_bars", []) or []),
                lambda digest: _raw_id_for_digest(raw_ids, digest),
                batch.warnings,
                force=force,
                current_sessions=taiex_dates,
            )
            event_coverage = dict(batch.event_coverage or {})
            if not event_coverage:
                event_coverage = {
                    "status": "unsupported",
                    "denominator": "date_scoped_event_queries",
                    "verified_dates": [],
                    "empty_dates": [],
                    "unsupported_dates": [],
                    "partial_dates": [],
                    "observed_event_dates": sorted(
                        {item.event_date.isoformat() for item in batch.events}
                    ),
                    "reason": "event feed did not provide date-scoped coverage evidence",
                }
            # A historical batch (backfill, daily catch-up) does not query the
            # MOPS snapshot feeds.  Unless its date-scoped event list verified
            # the date (Issue #464), an earlier collect's stored coverage is
            # kept and the MOPS quality rows are left alone instead of being
            # degraded.  Weaker evidence never replaces a verified date.
            stored_coverage = stored_metadata.get("event_coverage")
            has_stored_coverage = isinstance(stored_coverage, dict) and bool(
                stored_coverage
            )
            batch_event_state = mops_events.coverage_state(event_coverage, score_date)
            keep_snapshot_evidence = (
                not getattr(batch, "snapshot_feeds", True)
                and has_stored_coverage
                and batch_event_state not in {"verified", "empty"}
            )
            if keep_snapshot_evidence or (
                has_stored_coverage
                and mops_events.STATE_RANK.get(
                    mops_events.coverage_state(stored_coverage, score_date), 0
                )
                > mops_events.STATE_RANK.get(batch_event_state, 0)
            ):
                event_coverage = dict(stored_coverage)
            if getattr(batch, "snapshot_feeds", True):
                industry_result = _ensure_official_groups(
                    db,
                    # A dormant instrument's memberships stay closed.
                    [
                        record
                        for record in batch.instruments
                        if instruments[(record.exchange, record.symbol)].status
                        != "dormant"
                    ],
                    instruments,
                    start_date,
                    score_date,
                    payloads=batch.payloads,
                    observed_now=utcnow(),
                    run_id=run.id,
                    previous_listing_dates=previous_listing_dates,
                )
                batch.warnings.extend(industry_result["newlisting"]["warnings"])
                # Only today's lists say what is listed now; a historical
                # batch carries no such observation of its sessions.
                status_result = apply_instrument_status(
                    db,
                    plan_instrument_status(
                        db,
                        batch.instruments,
                        universe_evidence(
                            batch.payloads,
                            lambda capture: raw_ids.get(
                                (capture.source, capture.sha256)
                            ),
                        ),
                    ),
                )
                batch.warnings.extend(status_result["warnings"])
            else:
                # A historical batch carries today's universe, which is not an
                # observation of the requested session's classification.
                industry_result = {
                    "status": "not_requested",
                    "reason": "historical batch without current snapshot feeds",
                }
                status_result = dict(industry_result)
            # An earlier unmatched_bar code may have an instrument now (a new
            # listing whose list lagged its first session): write its bars
            # from the stored raw (Issue #388).  Imported here because
            # instrument_repair imports this module.
            # A failure here must not fail the day's quotes (like the
            # strategy_levels step): the savepoint drops only the backfill's
            # writes, the rows stay open and the error goes to the metadata.
            from worker.instrument_repair import backfill_unmatched_bars

            try:
                with db.begin_nested():
                    unmatched_backfill = {
                        "status": "success",
                        **backfill_unmatched_bars(db),
                    }
            except Exception as exc:
                unmatched_backfill = {
                    "status": "failed",
                    "error": f"{type(exc).__name__}: {exc}"[:500],
                    "written": [],
                    "pending": [],
                }
            unmatched_bars = record_unmatched_bars(db, unmatched, score_date)
            # The sessions' official margin-trading lists, from the margin
            # reports just stored (Issue #392).  Like the backfill above, a
            # failure must not fail the day's quotes; analyze then keeps the
            # margin data of those sessions missing.
            try:
                with db.begin_nested():
                    margin_list_result = sync_margin_lists(
                        db, sorted({chip.trading_date for chip in batch.chips})
                    )
                    if margin_list_result["status"] == "failed":
                        # Drop the sessions written before the bad file.
                        raise MarginListError(str(margin_list_result["error"]))
            except Exception as exc:
                margin_list_result = {
                    "status": "failed",
                    "error": f"{type(exc).__name__}: {exc}"[:500],
                }
            # The sessions' official no-trade days, from the quote reports
            # just stored (Issue #454).  A failure must not fail the day's
            # quotes; coverage then counts those days as missing.
            try:
                with db.begin_nested():
                    no_trade_result = sync_no_trade_days(
                        db, sorted(normalized_date_set)
                    )
                    if no_trade_result["status"] == "failed":
                        raise NoTradeDayError(str(no_trade_result["error"]))
            except Exception as exc:
                no_trade_result = {
                    "status": "failed",
                    "error": f"{type(exc).__name__}: {exc}"[:500],
                }
            notices = list(getattr(batch, "notices", []) or [])
            if no_trade_result["status"] == "failed":
                notices.append(
                    "no-trade day sync failed and wrote nothing: "
                    + str(no_trade_result.get("error"))
                )
            if margin_list_result["status"] == "failed":
                notices.append(
                    "margin list sync failed and wrote nothing: "
                    + str(margin_list_result.get("error"))
                )
            if margin_list_result.get("suspicious_drop"):
                notices.append(
                    "margin lists more than 5% shorter than the previous one were "
                    "not written: "
                    + ", ".join(margin_list_result["suspicious_drop_samples"])
                )
            if unmatched_backfill["status"] == "failed":
                notices.append(
                    "unmatched_bar backfill failed and wrote nothing: "
                    + unmatched_backfill["error"]
                )
            if unmatched_backfill["written"]:
                notices.append(
                    f"{len(unmatched_backfill['written'])} bars of earlier unmatched_bar "
                    "codes written from stored raw"
                )
            if unmatched_bars:
                notices.append(
                    f"{len(unmatched_bars)} ordinary-share codes had official quote "
                    "rows but no instrument; recorded as data_quality unmatched_bar"
                )
            expected_chip_dates = {
                record.trading_date
                for record in batch.bars
                if start_date <= record.trading_date <= score_date
                and record.exchange in {"TWSE", "TPEx"}
                and record.symbol != "TAIEX"
            }
            expected_chip_symbols = {
                (record.exchange, record.symbol)
                for record in batch.instruments
                if record.instrument_type in {"stock", "etf", "ipo"}
            }
            for exchange in ("TWSE", "TPEx"):
                expected_keys = {
                    (exchange, symbol)
                    for source_exchange, symbol in expected_chip_symbols
                    if source_exchange == exchange
                }
                observed = {
                    (record.exchange, record.symbol, record.trading_date)
                    for record in batch.chips
                    if record.exchange == exchange
                }
                complete_rows = sum(
                    1
                    for record in batch.chips
                    if record.exchange == exchange
                    and all(
                        _safe_float(value) is not None
                        for value in (
                            record.foreign_buy,
                            record.trust_buy,
                            record.dealer_buy,
                            record.margin_balance,
                            record.margin_change,
                        )
                    )
                )
                expected_count = len(expected_chip_dates) * len(expected_keys)
                chip_complete = bool(
                    expected_count
                    and len(observed) >= expected_count
                    and complete_rows == len(observed)
                )
                _upsert_quality(
                    db,
                    "chip_snapshots",
                    exchange,
                    score_date,
                    "complete"
                    if chip_complete
                    else ("partial" if observed else "missing"),
                    [] if chip_complete else ["institutional_flow", "margin_balance"],
                    {
                        "records": sum(
                            1 for record in batch.chips if record.exchange == exchange
                        ),
                        "complete_records": complete_rows,
                        "expected_records": expected_count,
                        "coverage": len(observed) / expected_count
                        if expected_count
                        else 0.0,
                        "data_as_of": sorted(
                            {
                                record.trading_date.isoformat()
                                for record in batch.chips
                                if record.exchange == exchange
                            }
                        ),
                    },
                    source=exchange.lower(),
                )
            if not keep_snapshot_evidence:
                mops_events.record_quality(
                    db, score_date, event_coverage, list(batch.events)
                )
            # Friday's and a holiday eve's evening announcements are in the
            # next calendar date's list, which no weekday daily queries: also
            # query the unanswered dates since the last answered one (#464).
            event_gap: dict[str, Any] = {"dates": [], "coverage": {}, "warnings": []}
            mops_fetcher = getattr(active_adapter, "mops_fetcher", None)
            if mops_fetcher is not None:
                try:
                    event_gap = mops_events.fill_gap_dates(
                        db, run, score_date, mops_fetcher, instruments
                    )
                except Exception as exc:  # non-core: never fails the collect
                    event_gap["warnings"] = [
                        f"{mops_events.WARNING_PREFIX}: gap dates: {exc}"
                    ]
            for exchange in () if keep_snapshot_evidence else ("TWSE", "TPEx"):
                fundamental_count = sum(
                    item.exchange == exchange for item in batch.fundamentals
                )
                _upsert_quality(
                    db,
                    "mops_fundamentals",
                    exchange,
                    score_date,
                    "complete" if fundamental_count else "partial",
                    [] if fundamental_count else ["fundamental_snapshots"],
                    {"records": fundamental_count, "endpoint": "official MOPS EPS"},
                    source=exchange.lower(),
                )
            next_collected = _next_collected_date(db, score_date)
            for instrument in instruments.values():
                has_ohlcv = (
                    instrument.exchange,
                    instrument.symbol,
                ) in normalized_instruments
                _record_instrument_quality(
                    db,
                    f"{instrument.exchange}:{instrument.symbol}",
                    score_date,
                    "complete" if has_ohlcv else "missing",
                    [] if has_ohlcv else ["ohlcv"],
                    {
                        "source": instrument.exchange,
                        "backfill_start": start_date.isoformat(),
                    },
                    instrument.exchange.lower(),
                    next_collected=next_collected,
                )
            latest_bar_date = max(normalized_dates) if normalized_dates else None
            # A core source warning means the official snapshot is usable only
            # as a partial, explicitly qualified state. In particular, a
            # historical MI_INDEX CDN failure must not appear complete merely
            # because the latest requested date happened to be present.  A
            # non-core warning (MOPS, TPEx suspension feeds) is recorded but
            # does not hold back analysis of complete market data.
            core_warnings, noncore_warnings = split_collect_warnings(batch.warnings)
            noncore_warnings += list(event_gap["warnings"])
            if latest_bar_date is None and verified_no_data_dates:
                run.status = "skipped"
            else:
                run.status = (
                    "success"
                    if latest_bar_date == score_date
                    and normalized_index_bars > 0
                    and not core_warnings
                    and not verified_no_data_dates
                    else "partial"
                )
            run.records = normalized_bars
            run.data_as_of = latest_bar_date.isoformat() if latest_bar_date else None
            run.error = None
            run.finished_at = utcnow()
            run.metadata_json = {
                "records": normalized_bars,
                "taiex_records": normalized_index_bars,
                "chips": normalized_chips,
                "actions": len(batch.actions),
                "events": len(batch.events),
                "fundamentals": len(batch.fundamentals),
                "market_summaries": market_summaries,
                "emerging_issuers": emerging_issuers,
                "monthly_revenues": monthly_revenues,
                "trading_halts": trading_halts,
                "capital_reduction_factors": reduction_factors,
                "index_daily_bars": index_daily_bars,
                "futures_daily_bars": futures_daily_bars,
                "raw_payloads": raw_payload_count,
                # Issue #579: the endpoint each TPEx core feed was read from.
                "feed_sources": dict(getattr(batch, "feed_sources", {}) or {}),
                "warnings": list(batch.warnings),
                "core_warnings": core_warnings,
                "noncore_warnings": noncore_warnings,
                "notices": notices,
                "unmatched_bars": unmatched_bars,
                "unmatched_backfill": unmatched_backfill,
                # Issue #692: only a research history creates them.
                **(
                    {"history_instruments_created": history_instruments}
                    if history_instruments
                    else {}
                ),
                "margin_lists": margin_list_result,
                "no_trade_days": no_trade_result,
                "instrument_status_sync": status_result,
                "value_conflicts": len(value_conflicts),
                "value_conflict_samples": _json_safe(
                    value_conflicts[:MAX_RECORDED_VALUE_CONFLICTS]
                ),
                "value_fills": len(value_fills),
                # Accumulated over the runs that share this request key (the
                # daily collects of a day, e.g. 21:30 and its 23:00 retry), like the
                # industry history.
                "value_fill_groups": list(
                    stored_metadata.get("value_fill_groups", []) or []
                )
                + _value_fill_groups(value_fills),
                # Every institutional value a later capture replaced, with the
                # stored value and both raw ids; accumulated like the fills.
                "value_revisions": len(value_revisions),
                "value_revision_rows": list(
                    stored_metadata.get("value_revision_rows", []) or []
                )
                + _json_safe(value_revisions),
                "no_data_dates": [item.isoformat() for item in verified_no_data_dates],
                "event_coverage": event_coverage,
                # Accumulated over the runs of this request key, like the fills.
                "event_gap_coverage": {
                    **dict(stored_metadata.get("event_gap_coverage", {}) or {}),
                    **event_gap["coverage"],
                },
                "industry_membership_observations": industry_result,
                "industry_observation_history": list(
                    stored_metadata.get("industry_observation_history", [])
                )
                + (
                    [stored_metadata["industry_membership_observations"]]
                    if "industry_membership_observations" in stored_metadata
                    else []
                ),
                "industry_failed_attempts": list(
                    stored_metadata.get("industry_failed_attempts", [])
                ),
            }
            missing_run_fields: list[str] = []
            if run.status != "success":
                if latest_bar_date != score_date and not verified_no_data_dates:
                    missing_run_fields.append("requested_session")
                if normalized_index_bars == 0:
                    missing_run_fields.append("taiex")
                if core_warnings:
                    missing_run_fields.append("official_warnings")
                if verified_no_data_dates:
                    missing_run_fields.append("skipped_non_trading")
            _upsert_quality(
                db,
                "ingestion_run",
                request_key,
                score_date,
                run.status,
                missing_run_fields,
                {
                    "records": normalized_bars,
                    "taiex_records": normalized_index_bars,
                    "chips": normalized_chips,
                    "raw_payloads": raw_payload_count,
                    "requested_data_as_of": batch.data_as_of or score_date.isoformat(),
                    "data_as_of": run.data_as_of,
                    "warnings": batch.warnings,
                    "noncore_warnings": noncore_warnings,
                    "no_data_dates": [
                        item.isoformat() for item in verified_no_data_dates
                    ],
                    "event_coverage": event_coverage,
                },
                source="official",
            )
            # Project the Events this batch (snapshot or historical: catch-up,
            # backfill, the MOPS gap dates) wrote, after the memberships are in
            # place so the NewsItem relation carries the effective theme IDs.
            # The GETs then find the fingerprint current and do not project
            # (#476).  Idempotent; it keeps Event/raw provenance.  Only the
            # Events this collect touched, unless something else changed
            # since the checkpoint (Issue #715); the mode goes to the metadata.
            touched_events = db.info.pop(TOUCHED_EVENTS_KEY, {})
            full_reason = full_projection_reason(db, news_checkpoint, touched_events)
            if full_reason is None:
                news_projection = {
                    "mode": "incremental",
                    "events": len(touched_events),
                    "changed": project_touched_news(db, touched_events.values()),
                }
            else:
                news_projection = {
                    "mode": "full",
                    "reason": full_reason,
                    "changed": project_news(db),
                }
            run.metadata_json = {
                **run.metadata_json,
                "news_projection": news_projection,
            }
            db.commit()
            # After the commit: the news is stored whatever comes of its lists (#1978).
            update_news_list(db)
            futures_gap_fill = fill_collect_futures_gaps(
                db,
                run,
                getattr(active_adapter, "futures_history_get", None),
                score_date,
                enabled=bool(batch.snapshot_feeds)
                and run.status != "skipped"
                and score_date not in verified_no_data_dates,
            )
            # Valuation, securities lending and day trades (Issue #1616): after
            # the collect is committed, non-core, its own runs.  It imports
            # this module.
            from worker.valuation_sbl_collect import collect_step

            valuation_sbl = collect_step(
                db,
                run,
                getattr(active_adapter, "valuation_sbl_fetch", None),
                score_date,
                enabled=bool(batch.snapshot_feeds)
                and run.status != "skipped"
                and score_date not in verified_no_data_dates,
            )
            # The quarterly statements summaries (Issue #1643): the same rule.
            from worker.quarterly_statements_collect import (
                collect_step as statements_step,
            )

            quarterly_statements = statements_step(
                db,
                run,
                getattr(active_adapter, "quarterly_statements_fetch", None),
                score_date,
                enabled=bool(batch.snapshot_feeds)
                and run.status != "skipped"
                and score_date not in verified_no_data_dates,
            )
            return {
                "status": run.status,
                "date": score_date.isoformat(),
                "start_date": start_date.isoformat(),
                "data_as_of": run.data_as_of,
                "requested_data_as_of": batch.data_as_of or score_date.isoformat(),
                "futures_gap_fill": futures_gap_fill,
                "valuation_sbl": valuation_sbl,
                "quarterly_statements": quarterly_statements,
                "records": normalized_bars,
                "taiex_records": normalized_index_bars,
                "chips": normalized_chips,
                "chip_records": len(batch.chips),
                "raw_payloads": raw_payload_count,
                "actions": len(batch.actions),
                "events": len(batch.events),
                "fundamentals": len(batch.fundamentals),
                "market_summaries": market_summaries,
                "emerging_issuers": emerging_issuers,
                "monthly_revenues": monthly_revenues,
                "trading_halts": trading_halts,
                "capital_reduction_factors": reduction_factors,
                "index_daily_bars": index_daily_bars,
                "futures_daily_bars": futures_daily_bars,
                "event_coverage": event_coverage,
                "news_projection": news_projection,
                "event_gap_dates": {
                    day: mops_events.coverage_state(coverage, date.fromisoformat(day))
                    for day, coverage in event_gap["coverage"].items()
                },
                "run_id": run.id,
                "industry_membership_observations": industry_result,
                "feed_sources": dict(getattr(batch, "feed_sources", {}) or {}),
                "warnings": batch.warnings,
                "core_warnings": core_warnings,
                "noncore_warnings": noncore_warnings,
                "notices": notices,
                "unmatched_bars": unmatched_bars,
                "unmatched_backfill": unmatched_backfill,
                **(
                    {"history_instruments_created": history_instruments}
                    if history_instruments
                    else {}
                ),
                "margin_lists": margin_list_result,
                "no_trade_days": no_trade_result,
                "instrument_status_sync": status_result,
                "value_conflicts": len(value_conflicts),
                "value_fills": len(value_fills),
                "value_revisions": len(value_revisions),
                "no_data_dates": [item.isoformat() for item in verified_no_data_dates],
            }
        except Exception as exc:
            db.rollback()
            failed_run = db.get(IngestionRun, run.id)
            if failed_run:
                try:
                    # A failure before the capture commit should still retain
                    # payload metadata.  Official adapters expose captures
                    # made before a later endpoint failed; this keeps the
                    # failed run auditable instead of orphaning raw evidence.
                    captured_payloads = (
                        batch.payloads
                        if batch is not None
                        else list(getattr(active_adapter, "captured_payloads", []))
                    )
                    captured_raw_ids: set[int] = set()
                    raw_persistence_errors: list[dict[str, Any]] = []
                    if captured_payloads:
                        for payload in captured_payloads:
                            try:
                                # A bad capture must not prevent recording the
                                # failed run or persisting the other captures.
                                with db.begin_nested():
                                    captured_raw_id = _upsert_raw_payload(
                                        db, failed_run, payload
                                    ).id
                                captured_raw_ids.add(captured_raw_id)
                            except Exception as raw_exc:
                                raw_persistence_errors.append(
                                    {
                                        "source": payload.source,
                                        "endpoint": payload.endpoint,
                                        "sha256": payload.sha256,
                                        "payload_path": str(payload.payload_path),
                                        "reason": f"{type(raw_exc).__name__}: {raw_exc}",
                                    }
                                )
                    raw_payload_count = len(captured_raw_ids)
                    failed_attempt = {
                        "status": "failed",
                        "error": str(exc),
                        "attempted_at_utc": utcnow().isoformat(),
                        "raw_payload_ids": sorted(captured_raw_ids),
                        "raw_persistence_errors": raw_persistence_errors,
                        "captures": [
                            {
                                "source": p.source,
                                "endpoint": p.endpoint,
                                "sha256": p.sha256,
                                "payload_path": str(p.payload_path),
                                "collected_at": p.collected_at.isoformat()
                                if isinstance(p.collected_at, datetime)
                                else None,
                                "invalid_timestamp_value": str(p.collected_at)
                                if p.collected_at is not None
                                and not isinstance(p.collected_at, datetime)
                                else None,
                                "timestamp_status": "provided"
                                if isinstance(p.collected_at, datetime)
                                else "missing_or_invalid",
                            }
                            for p in captured_payloads
                        ],
                    }
                    failed_run.metadata_json = {
                        **stored_metadata,
                        "industry_observation_attempt": failed_attempt,
                        "industry_failed_attempts": list(
                            stored_metadata.get("industry_failed_attempts", [])
                        )
                        + [failed_attempt],
                    }
                    failed_run.status = "failed"
                    failed_run.records = 0
                    failed_run.error = f"{type(exc).__name__}: {exc}"
                    failed_run.finished_at = utcnow()
                    failed_run.data_as_of = None
                    _upsert_quality(
                        db,
                        "ingestion_run",
                        request_key,
                        score_date,
                        "failed",
                        ["official_payload_normalization"],
                        {"error": failed_run.error, "raw_payloads": raw_payload_count},
                        source="official",
                    )
                    db.commit()
                except Exception:
                    db.rollback()
            return {
                "status": "failed",
                "date": score_date.isoformat(),
                "start_date": start_date.isoformat(),
                "records": 0,
                "raw_payloads": raw_payload_count,
                "run_id": run.id,
                "error": f"{type(exc).__name__}: {exc}",
                "warnings": getattr(locals().get("batch"), "warnings", []),
                "no_data_dates": [
                    item.isoformat()
                    for item in getattr(locals().get("batch"), "no_data_dates", [])
                ],
            }


def analyze(
    *, init_schema: bool = True, collect_run_id: int | None = None
) -> dict[str, Any]:
    if init_schema:
        init_db()
    with SessionLocal() as db:
        result = _analyze_session(
            db, collect_run_id=collect_run_id, checkpoint=db.commit
        )
        if result.get("status") == "success":
            db.commit()
        return result


def _analyze_session(
    db: Session,
    *,
    capture: Any = None,
    collect_run_id: int | None = None,
    checkpoint: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Run analysis in the caller's session; only explicit callers capture.

    ``collect_run_id`` pins the official collect run to analyze (the daily
    job passes its own, which may be an idempotently reused older row);
    otherwise the most recently updated official collect run is used.

    ``checkpoint`` (``analyze`` passes ``db.commit``) is called after every
    ANALYZE_COMMIT_BATCH instruments' features and after the group scores, so
    each write transaction is short.  Every write is recomputed from stored
    bars, so a failed run leaves only rows a rerun would write identically.
    Writes are flushed only at those points; reads in between never depend on
    unflushed rows, so the stored results match a single transaction.
    """
    _MARGIN_LIST_CACHE.clear()
    query = select(IngestionRun).where(
        IngestionRun.run_type == "collect",
        IngestionRun.source == "official",
    )
    if collect_run_id is not None:
        query = query.where(IngestionRun.id == collect_run_id)
    latest_run = db.scalar(
        query.order_by(desc(IngestionRun.updated_at), desc(IngestionRun.id)).limit(1)
    )
    if latest_run:
        if latest_run.status != "success" or not latest_run.data_as_of:
            return {
                "status": "skipped",
                "reason": "latest_official_collection_is_not_complete",
                "date": latest_run.data_as_of,
                "signals_upserted": 0,
            }
        try:
            score_date = date.fromisoformat(latest_run.data_as_of[:10])
        except ValueError:
            return {
                "status": "skipped",
                "reason": "latest_official_collection_has_invalid_data_as_of",
                "date": latest_run.data_as_of,
                "signals_upserted": 0,
            }
    else:
        return {"status": "no_data", "signals_upserted": 0}
    instruments = db.scalars(
        select(Instrument).where(Instrument.status == "active")
    ).all()
    for position, instrument in enumerate(instruments, start=1):
        if (
            capture is not None
            and getattr(capture, "input_provenance", None)
            == "selected-bar-prior-volumes/v1"
        ):
            _calculate_features(
                db, instrument, capture=capture, capture_date=score_date
            )
        else:
            _calculate_features(db, instrument)
        if position % ANALYZE_COMMIT_BATCH == 0:
            db.flush()
            if checkpoint is not None:
                checkpoint()
    db.flush()
    if checkpoint is not None:
        checkpoint()
    _calculate_group_scores(db, score_date)
    strategies = _ensure_strategies(db)
    if checkpoint is not None:
        checkpoint()
    signals_upserted = _generate_signals(db, score_date, strategies, capture=capture)
    db.flush()
    return {
        "status": "success",
        "date": score_date.isoformat(),
        "signals_upserted": signals_upserted,
        "execution_calendar": _execution_calendar_summary(db, score_date),
    }


def _execution_calendar_summary(db: Session, score_date: date) -> dict[str, Any]:
    """Whether the day's signals got an earliest execution date (#294).

    Kept in the analyze step's details: an empty date never fails analyze,
    so the reason and the count of signals without one are what show it
    (and the watchdog's execution_calendar invariant).
    """

    answer = _next_execution_date(db, score_date)
    return {
        "status": "available" if answer.date else "unavailable",
        "reason": answer.reason,
        "missing_year": answer.missing_year,
        "next_session": answer.date.isoformat() if answer.date else None,
        "raw_payload_ids": list(answer.raw_payload_ids),
        "signals_without_date": db.scalar(
            select(func.count(Signal.id)).where(
                Signal.signal_date == score_date,
                Signal.signal_key.like("analysis-%"),
                Signal.earliest_execution_date.is_(None),
            )
        ),
    }


def _field_action_factor(
    action: CorporateAction, reference_price: float | None
) -> tuple[float, bool]:
    """The factor of one row's split, free-share and cash fields (現行公式)."""
    factor = 1.0
    applied = False
    if action.split_ratio and action.split_ratio > 0:
        # Feeds differ: some publish the ratio as 2 (two post-split
        # shares per old share), while fixtures/normalized records may
        # already publish the raw-price factor 0.5.  Both represent the
        # same signal-basis -> post-action-basis direction.
        factor = (
            factor / action.split_ratio
            if action.split_ratio > 1
            else factor * action.split_ratio
        )
        applied = True
    if action.stock_dividend_ratio and action.stock_dividend_ratio > 0:
        factor /= 1.0 + action.stock_dividend_ratio
        applied = True
    if (
        action.cash_dividend
        and reference_price
        and reference_price > action.cash_dividend
    ):
        factor *= (reference_price - action.cash_dividend) / reference_price
        applied = True
    return factor, applied


# (除權息前收盤價, 除權息參考價) keys: TPEx OpenAPI/exDailyQ, then TWSE TWT49U.
# Unlike 減除股利參考價 (action_factor_check), 除權息參考價 includes a cash
# capital increase (現金增資認購): 3691 2026-10-27 is 106.15 / 109.00.
_OFFICIAL_EX_RIGHTS_PRICES = (
    ("ClosePriceBeforeExRightsDiviend", "ExRightsDiviendQuote"),
    ("除權息前收盤價", "除權息參考價"),
)


def official_ex_rights_prices(details: dict[str, Any]) -> tuple[float, float] | None:
    """A row's published (除權息前收盤價, 除權息參考價), or None (TWT48U has none)."""
    for before_key, quote_key in _OFFICIAL_EX_RIGHTS_PRICES:
        before = _safe_float(parse_number(details.get(before_key)))
        quote = _safe_float(parse_number(details.get(quote_key)))
        if before and quote and before > 0 and quote > 0:
            return before, quote
    return None


def _explicit_price_factor(action: CorporateAction) -> float | None:
    explicit = _safe_float((action.details_json or {}).get("price_factor"))
    return explicit if explicit is not None and explicit > 0 else None


def official_reference_factor(action: CorporateAction) -> float | None:
    """除權息參考價 / 除權息前收盤價 when it decides the row's factor (#394), else None.

    It decides when the row publishes official ex-rights prices and its
    fields do not reproduce that reference within ACTION_REFERENCE_TOLERANCE:
    a cash capital increase or subscription (3691 2026-10-27: 0.9739), or a
    row whose wrong fields #386 left out (factor_mismatch).  When the fields
    do reproduce it, the field factor is the same official ratio before the
    0.01 cut, so an ordinary dividend keeps its unrounded factor.  An explicit
    ``price_factor`` comes first.

    A row the write guard passed for employee bonus shares (#891, dated
    before 2009) always takes the official ratio: its fields leave out those
    shares, and even where they happen to reproduce 除權息參考價 (2451
    2007-09-10, a subscription: 122.722 against 122.72) the factor stays the
    one the row had while its fields were empty.
    """
    if _explicit_price_factor(action) is not None:
        return None
    official = official_ex_rights_prices(action.details_json or {})
    if official is None:
        return None
    before, quote = official
    if (
        action.action_date is not None
        and action.action_date < EMPLOYEE_BONUS_COUNTED_BEFORE
        # The basis needs a positive ratio; a dividend-only or #821 row skips
        # the comparison.
        and (action.stock_dividend_ratio or 0) > 0
        and (action_factor_check(action) or {}).get("basis") == EMPLOYEE_BONUS_BASIS
    ):
        return quote / before
    own, _applied = _field_action_factor(action, before)
    # Prices are published in 0.01 units; rounding the gap keeps a gap of
    # exactly 0.02 on the field side whatever the float noise.
    if round(abs(own * before - quote), 6) <= ACTION_REFERENCE_TOLERANCE:
        return None
    return quote / before


def _corporate_action_factor(
    actions: list[CorporateAction],
    *,
    fallback_reference_prices: dict[date, float] | None = None,
) -> tuple[float, bool]:
    """The cumulative raw price-basis factor of ``actions`` (docs/spec/indicators.md 還原因子).

    Per row: an explicit ``price_factor``; else the official reference ratio
    when it decides (``official_reference_factor``); else the field factor
    (現行公式), the cash dividend against the row's reference price or the
    fallback (TWT48U publishes no official prices).
    """
    factor = 1.0
    applied = False
    for action in actions:
        own = _explicit_price_factor(action)
        if own is None:
            own = official_reference_factor(action)
        if own is not None:
            factor *= own
            applied = True
            continue
        reference_price = action.reference_price
        if reference_price is None and fallback_reference_prices:
            reference_price = fallback_reference_prices.get(action.action_date)
        own, own_applied = _field_action_factor(action, reference_price)
        factor *= own
        applied = applied or own_applied
    return factor, applied


def _upsert_evaluation(
    db: Session,
    signal: Signal,
    bar: MarketBar,
    data: dict[str, Any],
    existing: dict[date, SignalEvaluation],
) -> SignalEvaluation:
    """Write one session's evaluation; ``existing`` is the signal's rows by date.

    ``existing`` is loaded once per signal (#841) instead of one query per
    session.
    """

    evaluation = existing.get(bar.trading_date)
    if not evaluation:
        evaluation = SignalEvaluation(
            signal_id=signal.id, session_date=bar.trading_date
        )
        db.add(evaluation)
        existing[bar.trading_date] = evaluation
    for key, value in data.items():
        setattr(evaluation, key, value)
    return evaluation


def _stored_settlements(db: Session, signal: Signal) -> dict[int, SignalSettlement]:
    return {
        row.horizon: row
        for row in db.scalars(
            select(SignalSettlement).where(SignalSettlement.signal_id == signal.id)
        )
    }


def _upsert_settlement(
    db: Session,
    signal: Signal,
    horizon: int,
    data: dict[str, Any],
    existing: dict[int, SignalSettlement],
) -> SignalSettlement:
    settlement = existing.get(horizon)
    if not settlement:
        settlement = SignalSettlement(signal_id=signal.id, horizon=horizon)
        db.add(settlement)
        existing[horizon] = settlement
    for key, value in data.items():
        setattr(settlement, key, value)
    return settlement


def _suspension_events(db: Session, instrument_id: int, last_date: date) -> list[Event]:
    """The instrument's suspension events that start on or before ``last_date``."""

    return list(
        db.scalars(
            select(Event).where(
                Event.instrument_id == instrument_id,
                Event.event_type == "suspension",
                Event.event_date <= last_date,
            )
        ).all()
    )


def _suspension_end(event: Event, current_date: date) -> date:
    """The interval end of a suspension event; ``current_date`` when unknown."""

    details = event.details_json or {}
    end_text = details.get("resumed_date") or details.get("interval_end")
    try:
        return date.fromisoformat(str(end_text)[:10]) if end_text else current_date
    except ValueError:
        return current_date


def _suspension_gap_in(
    events: Iterable[Event], previous_date: date, current_date: date
) -> bool:
    """Detect an official suspension interval hidden by a missing bar.

    Events that start after ``current_date`` are ignored, so one load up to
    the last tracked session serves every session of a signal (#841).
    """

    if current_date <= previous_date:
        return False
    for event in events:
        start = event.event_date
        if start > current_date:
            continue
        end = _suspension_end(event, current_date)
        if start > previous_date and start <= current_date and end >= start:
            return True
        if start <= previous_date < end and end >= current_date:
            return True
    return False


def _tracking_inputs(
    db: Session,
    instrument_id: int,
    start_after: date,
    *,
    evaluation_cutoff: date | None = None,
) -> tuple[list[MarketBar], list[TrackBar]]:
    """The tracked sessions after ``start_after`` and their price bases.

    Shared by signal and plan tracking: at most TRACKING_WINDOW_SESSIONS stored
    bars after ``start_after`` (none after ``evaluation_cutoff``), each with the
    corporate-action factor from ``start_after``'s price basis and whether an
    official suspension interval hid a missing session before it.
    """

    bars = db.scalars(
        select(MarketBar)
        .where(
            MarketBar.instrument_id == instrument_id,
            MarketBar.trading_date > start_after,
            *(
                [MarketBar.trading_date <= evaluation_cutoff]
                if evaluation_cutoff is not None
                else []
            ),
        )
        .order_by(MarketBar.trading_date)
        .limit(TRACKING_WINDOW_SESSIONS)
    ).all()
    if not bars:
        return [], []
    action_rows = db.scalars(
        select(CorporateAction).where(
            CorporateAction.instrument_id == instrument_id,
            CorporateAction.action_date > start_after,
            CorporateAction.action_date <= bars[-1].trading_date,
            *(
                [CorporateAction.action_date <= evaluation_cutoff]
                if evaluation_cutoff is not None
                else []
            ),
        )
    ).all()
    # TWSE's daily corporate-action feed usually carries the cash/stock
    # amounts but not the pre-ex reference price.  Use the last official bar
    # before the action as a deterministic fallback; without this, a cash
    # dividend would be stored yet silently left unadjusted in OOS returns.
    fallback_reference_prices: dict[date, float] = {}
    for action in action_rows:
        if action.reference_price is not None:
            continue
        previous_bar = db.scalar(
            select(MarketBar)
            .where(
                MarketBar.instrument_id == instrument_id,
                MarketBar.trading_date < action.action_date,
            )
            .order_by(desc(MarketBar.trading_date))
            .limit(1)
        )
        if previous_bar:
            previous_close = _safe_float(previous_bar.close)
            if previous_close and previous_close > 0:
                fallback_reference_prices[action.action_date] = previous_close
    tracked: list[TrackBar] = []
    previous_observed_date = start_after
    # One load for all sessions; each session reads only the events that
    # start on or before it, as the per-session query did (#841).
    suspension_events = _suspension_events(db, instrument_id, bars[-1].trading_date)
    for bar in bars:
        actions = [
            action for action in action_rows if action.action_date <= bar.trading_date
        ]
        factor, action_applied = _corporate_action_factor(
            actions,
            fallback_reference_prices=fallback_reference_prices,
        )
        suspension_gap = _suspension_gap_in(
            suspension_events,
            previous_observed_date,
            bar.trading_date,
        )
        previous_observed_date = bar.trading_date
        tracked.append(_track_bar(bar, factor, action_applied, suspension_gap))
    return list(bars), tracked


def _track_bar(
    bar: MarketBar, factor: float, action_applied: bool, suspension_gap: bool
) -> TrackBar:
    return TrackBar(
        trading_date=bar.trading_date,
        open=bar.open,
        high=bar.high,
        low=bar.low,
        close=bar.close,
        adj_close=bar.adj_close,
        volume=bar.volume,
        is_suspended=bool(bar.is_suspended),
        source=bar.source,
        data_time=bar.data_as_of.isoformat() if bar.data_as_of else None,
        factor=factor,
        action_applied=action_applied,
        suspension_gap=suspension_gap,
    )


def _prior_volume_average(
    db: Session, instrument_id: int, signal_date: date
) -> float | None:
    """The 20-session average volume ending on the signal day (all 20 > 0)."""

    volumes = db.scalars(
        select(MarketBar.volume)
        .where(
            MarketBar.instrument_id == instrument_id,
            MarketBar.trading_date <= signal_date,
        )
        .order_by(desc(MarketBar.trading_date))
        .limit(20)
    ).all()
    values = [volume for volume in volumes if volume and volume > 0]
    return sum(values) / len(values) if len(values) == 20 else None


def _chips_by_date(
    db: Session, instrument_id: int, days: list[date]
) -> dict[date, ChipSnapshot]:
    """The instrument's chip rows on ``days`` (one per day, uq_chip_snapshot_day)."""

    if not days:
        return {}
    return {
        row.trading_date: row
        for row in db.scalars(
            select(ChipSnapshot).where(
                ChipSnapshot.instrument_id == instrument_id,
                ChipSnapshot.trading_date.in_(days),
            )
        )
    }


def track_levels(row: Any) -> TrackLevels:
    """The tracked levels of a signal or a tracking plan (same column names)."""

    return TrackLevels(
        entry_type=row.entry_type,
        breakout_price=row.breakout_price,
        pullback_low=row.pullback_low,
        pullback_high=row.pullback_high,
        invalid_price=row.invalid_price,
        target_1=row.target_1,
    )


def _group_confirmation(
    db: Session,
    instrument_id: int,
    signal_date: date,
    cache: dict[tuple[int, date], bool] | None = None,
) -> str:
    """``subgroup_confirmation`` of a signal: the same for all its sessions.

    ``cache`` keeps the answer per (instrument, signal day) for one evaluate
    run: the step writes no group rows, so every signal of that instrument-day
    (one per strategy) reads the same groups (#841).
    """

    key = (instrument_id, signal_date)
    if cache is not None and key in cache:
        available = cache[key]
    else:
        available = bool(_best_group_for_signal(db, instrument_id, signal_date))
        if cache is not None:
            cache[key] = available
    return "available" if available else "missing"


def _chip_confirmations(chip: ChipSnapshot | None) -> tuple[str, str]:
    """(institutional, leverage) confirmation of one session's chip row."""

    flow_confirmation = "missing"
    margin_confirmation = "missing"
    if chip and all(
        _safe_float(value) is not None
        for value in (chip.foreign_buy, chip.trust_buy, chip.dealer_buy)
    ):
        flow_confirmation = "available"
        margin_confirmation = (
            "available" if _safe_float(chip.margin_balance) is not None else "missing"
        )
    return flow_confirmation, margin_confirmation


def _evaluate_signal_tracking(
    db: Session,
    signal: Signal,
    *,
    evaluation_cutoff: date | None = None,
    group_cache: dict[tuple[int, date], bool] | None = None,
) -> tuple[int, int]:
    bars, tracked = _tracking_inputs(
        db,
        signal.instrument_id,
        signal.signal_date,
        evaluation_cutoff=evaluation_cutoff,
    )
    if not bars:
        if evaluation_cutoff is not None:
            existing_settlements = _stored_settlements(db, signal)
            for horizon in (5, 20):
                _upsert_settlement(
                    db,
                    signal,
                    horizon,
                    {
                        "settlement_date": evaluation_cutoff,
                        "final_status": "incomparable",
                        "first_trigger": None,
                        "return_or_risk": None,
                        "incomparable_reason": "no post-signal session available before backtest cutoff",
                        "source": signal.source_report,
                        "data_time": evaluation_cutoff.isoformat(),
                        "execution_date": None,
                        "execution_price": None,
                        "comparable": False,
                        "data_quality": "incomplete",
                        "tracking_rules": TRACKING_RULES,
                    },
                    existing_settlements,
                )
            signal.data_quality = "incomplete"
            return 0, 2
        return 0, 0
    instrument = db.get(Instrument, signal.instrument_id)
    if not instrument:
        return 0, 0
    prior_volume_average = _prior_volume_average(
        db, signal.instrument_id, signal.signal_date
    )
    # Read once per signal what used to be read once per session (#841): the
    # chip rows of the tracked sessions, the signal's stored rows, and its
    # group confirmation (the same for every session).
    chips = _chips_by_date(db, signal.instrument_id, [bar.trading_date for bar in bars])
    existing_evaluations = {
        row.session_date: row
        for row in db.scalars(
            select(SignalEvaluation).where(SignalEvaluation.signal_id == signal.id)
        )
    }
    group_confirmation = _group_confirmation(
        db, signal.instrument_id, signal.signal_date, group_cache
    )
    path, rows, settlement_rows = _tracking_outcome(
        signal, bars, tracked, chips, group_confirmation, prior_volume_average
    )
    for bar, data in zip(bars, rows):
        _upsert_evaluation(db, signal, bar, data, existing_evaluations)
    _apply_signal_outcome(signal, path, rows, len(bars))
    existing_settlements = _stored_settlements(db, signal)
    for horizon, data in settlement_rows.items():
        _upsert_settlement(db, signal, horizon, data, existing_settlements)
    return len(rows), len(settlement_rows)


def _tracking_outcome(
    signal: Any,
    bars: list[Any],
    tracked: list[TrackBar],
    chips: Mapping[date, Any],
    group_confirmation: str,
    prior_volume_average: float | None,
) -> tuple[Any, list[dict[str, Any]], dict[int, dict[str, Any]]]:
    """The path, evaluation rows and T+5/T+20 settlements of one signal.

    Pure: the tracked write and the settled check (#841) both build their
    rows here, so the check compares with exactly what tracking would write.
    ``bars`` are the tracked market bars, ``chips`` their chip rows by date.
    """

    path = track_path(track_levels(signal), tracked, rules=TRACKING_RULES)
    rows: list[dict[str, Any]] = []
    for bar, session in zip(bars, path.sessions):
        flow_confirmation, margin_confirmation = _chip_confirmations(
            chips.get(bar.trading_date)
        )
        rows.append(
            {
                "session_no": session.session_no,
                "ohlc_json": {
                    "open": bar.open,
                    "high": bar.high,
                    "low": bar.low,
                    "close": bar.close,
                    "adj_close": bar.adj_close,
                },
                "volume": bar.volume,
                "volume_ratio_20d": (
                    bar.volume / prior_volume_average
                    if prior_volume_average and bar.volume is not None
                    else None
                ),
                "pullback_price_trigger": session.pullback_trigger,
                "breakout_price_trigger": session.breakout_trigger,
                "target_price_trigger": session.target_trigger,
                "invalid_price_trigger": session.invalid_trigger,
                "institutional_confirmation": flow_confirmation,
                "leverage_confirmation": margin_confirmation,
                "subgroup_confirmation": group_confirmation,
                "full_confirmation": flow_confirmation == "available"
                and margin_confirmation == "available"
                and group_confirmation == "available",
                "status": session.status,
                "reason": session.reason,
                "source": session.source,
                "data_time": session.data_time,
                "execution_date": session.execution_date,
                "execution_price": session.execution_price,
                "adjusted_ohlc_json": session.adjusted,
                "corporate_action_applied": session.action_applied,
                "suspended": session.suspended,
                "comparable": session.comparable,
                "trigger_order": session.trigger_order,
                "data_quality": "incomplete" if not session.comparable else "complete",
            }
        )
    settlements = {horizon: settle(path, horizon) for horizon in (5, 20)}
    return path, rows, settlements


def _apply_signal_outcome(
    signal: Any, path: Any, rows: list[dict[str, Any]], session_count: int
) -> None:
    """Set the signal's execution, lifecycle status and data quality from its path."""

    signal.data_quality = signal.data_quality or "complete"
    # A recomputation under newer rules may no longer fill (tracking_v2 does
    # not enter on a gap beyond the target or the invalid price).
    signal.execution_date = path.execution_date if path.executed else None
    signal.execution_price = path.execution_price if path.executed else None
    if path.skip_reason is not None:
        # tracking_v2: the fill session opened beyond the target or the
        # invalid price, so the entry is never taken; the signal ends now
        # instead of staying conditional (or keeping a v1 outcome) for the
        # rest of the window.
        _set_signal_status(signal, "expired")
    elif not path.executed:
        # A daily run may only have a partial post-signal history.  Keep the
        # conditional/observation state until the full 20-session window is
        # available; otherwise a T+5 run would permanently block T+20 OOS.
        if session_count >= TRACKING_WINDOW_SESSIONS:
            _set_signal_status(signal, "expired")
    elif path.ambiguous:
        _set_signal_status(signal, "incomparable")
    elif path.first_outcome == "invalidated":
        _set_signal_status(signal, "invalidated")
    elif path.first_outcome == "target_1_hit":
        _set_signal_status(signal, "target_1_hit")
    else:
        _set_signal_status(signal, "active")
    if path.ambiguous or any(row["comparable"] is False for row in rows):
        signal.data_quality = "incomplete"


# The daily evaluate tracks and commits this many signals at a time (#640).
# The session does not autoflush, so until a commit it holds every signal,
# evaluation and settlement it wrote; one transaction over all open signals
# outgrew the 2 GB scheduler container.
EVALUATE_TRACKING_BATCH = 2000
# The settled check (#841) reads this many signals' stored rows per query.
EVALUATE_SETTLED_BATCH = 500
# The statuses the daily evaluate still tracks (expired and the data/level
# failures are final).
EVALUATE_OPEN_STATUSES = frozenset(
    {
        "conditional",
        "active",
        "target_1_hit",
        "invalidated",
        "observation",
        "incomparable",
    }
)


def _settled_signal_ids(
    db: Session,
    signal_ids: Iterable[int],
    *,
    group_cache: dict[tuple[int, date], bool],
) -> set[int]:
    """The selected signals whose recomputation would not change any row (#841).

    A signal is settled only when all of these hold (docs/ops/SCHEDULING.md
    增量規則); otherwise it is tracked:

    - R1 full window: it has 20 stored evaluations.
    - R2 corporate actions: none from the signal day to the last stored
      session (with one, the price factor would have to be recomputed).
    - R3 suspension events: none that starts by the last stored session and
      ends (or may end) on or after the signal day.
    - R4 same result: ``_tracking_outcome`` over the current first 20 bars,
      chips, group, prior volumes and the signal's current levels gives
      exactly the stored evaluations, the stored T+5/T+20 settlements and the
      signal's status, data quality and execution (``_apply_signal_outcome``
      from its current state).

    Under R2 and R3 the price factor is 1 and no session has a suspension
    gap, so R4 needs no corporate action or event reads.
    """

    # R1: the signals of ``signal_ids`` (the ones evaluate selected) with 20
    # stored evaluations.  The query reads only open analysis-* signals; the
    # selection itself is not run again.
    full_windows = set(
        db.scalars(
            select(SignalEvaluation.signal_id)
            .join(Signal, Signal.id == SignalEvaluation.signal_id)
            .where(
                Signal.signal_key.not_like(f"{BACKTEST_SIGNAL_PREFIX}%"),
                Signal.status.in_(EVALUATE_OPEN_STATUSES),
            )
            .group_by(SignalEvaluation.signal_id)
            .having(func.count(SignalEvaluation.id) == TRACKING_WINDOW_SESSIONS)
        ).all()
    )
    candidates = sorted(set(signal_ids) & full_windows)  # R1
    # R3 reads the suspension events once per run: those that start by the
    # latest stored bar (none can matter after it).
    latest_bar = db.scalar(select(func.max(MarketBar.trading_date)))
    suspensions: dict[int, list[Event]] = defaultdict(list)
    for event in db.scalars(
        select(Event).where(
            Event.event_type == "suspension",
            Event.instrument_id.is_not(None),
            *([Event.event_date <= latest_bar] if latest_bar else []),
        )
    ):
        suspensions[event.instrument_id].append(event)
    settled: set[int] = set()
    prior_averages: dict[tuple[int, date], float | None] = {}
    for start in range(0, len(candidates), EVALUATE_SETTLED_BATCH):
        chunk = list(candidates[start : start + EVALUATE_SETTLED_BATCH])
        settled |= _settled_in_chunk(
            db, chunk, group_cache, prior_averages, suspensions
        )
    return settled


def _settled_in_chunk(
    db: Session,
    chunk: list[int],
    group_cache: dict[tuple[int, date], bool],
    prior_averages: dict[tuple[int, date], float | None],
    suspensions: Mapping[int, list[Event]],
) -> set[int]:
    signals = {
        row.id: row for row in db.scalars(select(Signal).where(Signal.id.in_(chunk)))
    }
    evaluations: dict[int, dict[date, SignalEvaluation]] = defaultdict(dict)
    for row in db.scalars(
        select(SignalEvaluation).where(SignalEvaluation.signal_id.in_(chunk))
    ):
        evaluations[row.signal_id][row.session_date] = row
    settlements: dict[int, dict[int, SignalSettlement]] = defaultdict(dict)
    for row in db.scalars(
        select(SignalSettlement).where(SignalSettlement.signal_id.in_(chunk))
    ):
        settlements[row.signal_id][row.horizon] = row
    last = (
        select(
            SignalEvaluation.signal_id.label("signal_id"),
            func.max(SignalEvaluation.session_date).label("last_date"),
        )
        .where(SignalEvaluation.signal_id.in_(chunk))
        .group_by(SignalEvaluation.signal_id)
        .subquery()
    )
    # The bars and chip rows from the signal day to the last stored session:
    # R4 tracks the first 20 of these bars, as _tracking_inputs would.
    bars: dict[int, list[MarketBar]] = defaultdict(list)
    for signal_id, bar in db.execute(
        select(Signal.id, MarketBar)
        .join(last, last.c.signal_id == Signal.id)
        .join(
            MarketBar,
            and_(
                MarketBar.instrument_id == Signal.instrument_id,
                MarketBar.trading_date > Signal.signal_date,
                MarketBar.trading_date <= last.c.last_date,
            ),
        )
        .order_by(Signal.id, MarketBar.trading_date)
    ):
        bars[signal_id].append(bar)
    chips: dict[int, dict[date, ChipSnapshot]] = defaultdict(dict)
    for signal_id, chip in db.execute(
        select(Signal.id, ChipSnapshot)
        .join(last, last.c.signal_id == Signal.id)
        .join(
            ChipSnapshot,
            and_(
                ChipSnapshot.instrument_id == Signal.instrument_id,
                ChipSnapshot.trading_date > Signal.signal_date,
                ChipSnapshot.trading_date <= last.c.last_date,
            ),
        )
    ):
        chips[signal_id][chip.trading_date] = chip
    # R2: any corporate action inside the window.
    with_actions = set(
        db.scalars(
            select(Signal.id)
            .join(last, last.c.signal_id == Signal.id)
            .join(
                CorporateAction,
                and_(
                    CorporateAction.instrument_id == Signal.instrument_id,
                    CorporateAction.action_date > Signal.signal_date,
                    CorporateAction.action_date <= last.c.last_date,
                ),
            )
            .distinct()
        ).all()
    )
    settled: set[int] = set()
    for signal_id, signal in signals.items():
        stored = evaluations.get(signal_id, {})
        if not stored:
            continue  # the candidate query (R1) gave it 20 rows
        if signal_id in with_actions:
            continue  # R2
        last_date = max(stored)
        # R3: an event without a usable end counts as ending on the last
        # session (``_suspension_end``), so it is relevant.
        if any(
            event.event_date <= last_date
            and _suspension_end(event, last_date) >= signal.signal_date
            for event in suspensions.get(signal.instrument_id, ())
        ):
            continue
        key = (signal.instrument_id, signal.signal_date)
        if key not in prior_averages:
            prior_averages[key] = _prior_volume_average(
                db, signal.instrument_id, signal.signal_date
            )
        window = bars.get(signal_id, [])[:TRACKING_WINDOW_SESSIONS]
        if _tracking_unchanged(
            signal,
            window,
            chips.get(signal_id, {}),
            _group_confirmation(
                db, signal.instrument_id, signal.signal_date, group_cache
            ),
            prior_averages[key],
            stored,
            settlements.get(signal_id, {}),
        ):
            settled.add(signal_id)
    return settled


def _tracking_unchanged(
    signal: Signal,
    window: list[MarketBar],
    chips: Mapping[date, ChipSnapshot],
    group_confirmation: str,
    prior_volume_average: float | None,
    stored: Mapping[date, SignalEvaluation],
    stored_settlements: Mapping[int, SignalSettlement],
) -> bool:
    """R4: tracking ``signal`` now would write exactly what is stored.

    Nothing is written: the signal's fields are copied, and the copy gets the
    outcome.
    """

    if [bar.trading_date for bar in window] != sorted(stored):
        return False
    tracked = [
        _track_bar(bar, 1.0, False, False) for bar in window
    ]  # R2, R3: no action, no gap
    path, rows, settlement_rows = _tracking_outcome(
        signal, window, tracked, chips, group_confirmation, prior_volume_average
    )
    for bar, data in zip(window, rows):
        row = stored[bar.trading_date]
        if any(getattr(row, field) != value for field, value in data.items()):
            return False
    for horizon, data in settlement_rows.items():
        row = stored_settlements.get(horizon)
        if row is None or any(
            getattr(row, field) != value for field, value in data.items()
        ):
            return False
    outcome = SimpleNamespace(
        status=signal.status,
        data_quality=signal.data_quality,
        execution_date=signal.execution_date,
        execution_price=signal.execution_price,
    )
    _apply_signal_outcome(outcome, path, rows, len(window))
    return (
        outcome.status,
        outcome.data_quality,
        outcome.execution_date,
        outcome.execution_price,
    ) == (
        signal.status,
        signal.data_quality,
        signal.execution_date,
        signal.execution_price,
    )


def evaluate(*, init_schema: bool = True, force: bool = False) -> dict[str, Any]:
    """Track the open ``analysis-*`` signals (the daily evaluate step).

    Without ``force`` a settled signal (``_settled_signal_ids``, #841) keeps
    its rows; ``force=True`` recomputes every selected signal, for after a
    tracking-code fix or a backfill (docs/ops/SCHEDULING.md).
    """

    if init_schema:
        init_db()
    with SessionLocal() as db:
        # A backtest run tracks its own signals with its cutoff and request
        # key version; the daily step never re-tracks (rewrites) them.  A
        # signal whose 20-session window is complete and whose settlements
        # were computed with tracking_v1 keeps those rows: the history is not
        # rewritten with newer rules (#444).
        complete_windows = (
            select(SignalEvaluation.signal_id)
            .group_by(SignalEvaluation.signal_id)
            .having(func.count(SignalEvaluation.id) >= TRACKING_WINDOW_SESSIONS)
        )
        finished_v1 = select(SignalSettlement.signal_id).where(
            SignalSettlement.tracking_rules == TRACKING_RULES_V1,
            SignalSettlement.signal_id.in_(complete_windows),
        )
        selection = [
            Signal.signal_key.not_like(f"{BACKTEST_SIGNAL_PREFIX}%"),
            Signal.id.not_in(finished_v1),
            Signal.status.in_(EVALUATE_OPEN_STATUSES),
        ]
        # Only the ids are selected up front (the same selection as before);
        # the signals are loaded, tracked and committed one batch at a time.
        # Tracking a signal writes only its own rows and reads market data,
        # so a batch does not change what a later one tracks to: the result
        # equals one transaction over all of them.
        signal_ids = db.scalars(
            select(Signal.id).where(*selection).order_by(Signal.id)
        ).all()
        group_cache: dict[tuple[int, date], bool] = {}
        # The settled check reruns every night over every settled signal, so
        # its cost grows with them; the run reports it (#841).
        check_started = time.perf_counter()
        settled = (
            set()
            if force or not signal_ids
            else _settled_signal_ids(db, signal_ids, group_cache=group_cache)
        )
        settled_check_seconds = round(time.perf_counter() - check_started, 1)
        tracked_ids = [
            signal_id for signal_id in signal_ids if signal_id not in settled
        ]
        evaluations = 0
        settlements = 0
        for start in range(0, len(tracked_ids), EVALUATE_TRACKING_BATCH):
            batch = db.scalars(
                select(Signal)
                .where(
                    Signal.id.in_(tracked_ids[start : start + EVALUATE_TRACKING_BATCH])
                )
                .order_by(Signal.id)
            ).all()
            for signal in batch:
                current_evaluations, current_settlements = _evaluate_signal_tracking(
                    db, signal, group_cache=group_cache
                )
                evaluations += current_evaluations
                settlements += current_settlements
            db.commit()
            # Release the committed objects before the next batch is loaded.
            del batch
        if not signal_ids:
            return {
                "status": "no_data",
                "force": force,
                "signals_checked": 0,
                "signals_skipped": 0,
                "evaluations_written": 0,
                "settlements_written": 0,
            }
        latest_date = db.scalar(select(func.max(MarketBar.trading_date)))
        return {
            "status": "success",
            "date": latest_date.isoformat() if latest_date else None,
            "force": force,
            "signals_checked": len(signal_ids),
            "signals_skipped": len(settled),
            "settled_check_seconds": settled_check_seconds,
            "evaluations_written": evaluations,
            "settlements_written": settlements,
        }


def _backtest_assessment(metadata: dict[str, Any], *, status: str) -> str:
    """Return the run-level assessment even when no actionable group exists."""

    if status == "failed":
        return "failed"
    sample_days = metadata.get("score_session_count")
    try:
        sample_days = int(sample_days)
    except (TypeError, ValueError):
        sample_days = 0
    covered_days: int | None = None
    try:
        covered_days = (
            date.fromisoformat(str(metadata.get("end_date")))
            - date.fromisoformat(str(metadata.get("start_date")))
        ).days
    except (TypeError, ValueError):
        pass
    # A range of 93 calendar days or less is the technical three-month
    # verification boundary.  It remains insufficient even if a fixture has
    # many score sessions or no actionable signal at all.
    if sample_days < 60 or covered_days is None or covered_days <= 93:
        return "insufficient_sample"
    return "technical_only"


# technical backtest request keys are f"{BACKTEST_REQUEST_PREFIX}:{version}:..."
# (docs/spec/tracking.md 口徑版本); a new tracking rule version is a new key, so
# a run with the older rules keeps its signals and settlements as they are.
BACKTEST_REQUEST_PREFIX = "technical-backtest"
BACKTEST_TRACKING_RULES = {"v1": TRACKING_RULES_V1, "v2": TRACKING_RULES_V2}
# The key version of the current rules (app.tracking.TRACKING_RULES).
BACKTEST_TRACKING_VERSION = next(
    version
    for version, rules in BACKTEST_TRACKING_RULES.items()
    if rules == TRACKING_RULES
)
BACKTEST_SIGNAL_PREFIX = BACKTEST_PREFIX


def _run_signals(run_id: int, signal: Any = Signal) -> Any:
    """The signals of one backtest run (namespace ``backtest-<id>-``).

    A range on the unique ``signal_key`` index: ``-`` is followed by ``.``, so
    the range holds exactly the keys that start with the prefix.  A LIKE would
    read every signal of every run.  ``signal`` is ``Signal`` or an alias of it.
    """

    prefix = f"{BACKTEST_SIGNAL_PREFIX}{run_id}-"
    return and_(signal.signal_key >= prefix, signal.signal_key < f"{prefix[:-1]}.")


def backtest_tracking_version(request_key: str | None) -> str | None:
    """The tracking version of a technical backtest request key (v1, v2, ...)."""

    parts = (request_key or "").split(":")
    if len(parts) >= 2 and parts[0] == BACKTEST_REQUEST_PREFIX:
        return parts[1]
    return None


def summarize_backtest(db: Session, run_id: int | None = None) -> dict[str, Any]:
    """Summarize technical backtest settlements without claiming evidence."""

    run = (
        db.get(IngestionRun, run_id)
        if run_id is not None
        else db.scalar(
            select(IngestionRun)
            .where(IngestionRun.run_type == "backtest")
            .order_by(desc(IngestionRun.id))
            .limit(1)
        )
    )
    if not run:
        return {
            "run": None,
            "groups": [],
            "assessment": "no_run",
            "zero_actionable_count": 0,
        }
    return _summarize_backtest_run(db, run)


def _utc_iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    aware = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return aware.astimezone(timezone.utc).isoformat()


def _backtest_summary(
    run: IngestionRun,
    grouped: dict[tuple[str, str, str, int], dict[str, Any]],
    zero_actionable_count: int,
) -> dict[str, Any]:
    metadata = dict(run.metadata_json or {})
    # running / failed: the run is not a sample yet (_summarize_backtest_run).
    assessment = (
        _backtest_assessment(metadata, status=run.status)
        if run.status == "success"
        else run.status
    )
    for row in grouped.values():
        row["assessment"] = assessment
        row["interpretation"] = (
            "Technical workflow completed; sample is insufficient for a research conclusion."
            if row["assessment"] == "insufficient_sample"
            else "Technical workflow only; no optimization or OOS conclusion."
        )
    return {
        "run": {
            "id": run.id,
            "status": run.status,
            "run_type": run.run_type,
            "request_key": run.request_key,
            "tracking_version": backtest_tracking_version(run.request_key),
            "run_date": run.run_date.isoformat() if run.run_date else None,
            "data_as_of": run.data_as_of,
            # Stored naive UTC; the research page shows when a running run began (#581).
            "started_at": _utc_iso(run.started_at),
            "finished_at": _utc_iso(run.finished_at),
            "metadata": metadata,
            "assessment": assessment,
            "zero_actionable_count": zero_actionable_count,
        },
        "groups": sorted(
            grouped.values(),
            key=lambda row: (row["strategy"], row["instrument_type"], row["horizon"]),
        ),
        "assessment": assessment,
        "zero_actionable_count": zero_actionable_count,
    }


# Signals a backtest tracks per committed batch.
BACKTEST_TRACKING_BATCH = 2000


def _summarize_backtest_run(db: Session, run: IngestionRun) -> dict[str, Any]:
    """``summarize_backtest`` of one run, counted in SQL.

    A twelve-month run has over a million signals; loading them (about 14 KB
    each with their evidence) took more memory than the 2 GiB scheduler and the
    1 GiB api containers have (#484).

    A run that has not succeeded has no groups: it commits as it goes, so a
    running or failed run already has some signals and settlements, which must
    not read as a finished sample.  Its assessment is its status.
    """

    if run.status != "success":
        return _backtest_summary(run, {}, 0)
    actionable = (
        func.json_extract(func.sl_json(Signal.rule_evidence_json), "$.actionable") == 1
    )
    zero_actionable = (run.metadata_json or {}).get("zero_actionable_count")
    if type(zero_actionable) is not int:
        # A run that did not record it: the evidence of every signal is read.
        zero_actionable = db.scalar(
            select(func.count(Signal.id)).where(_run_signals(run.id))
        ) - db.scalar(
            select(func.count(Signal.id)).where(_run_signals(run.id), actionable)
        )
    # Only the run's settled signals are read: their ids come from the
    # signal_key and settlement indexes, where a filter on the joined signal's
    # key would read the evidence of every signal of the run (#484 review).
    run_signal = aliased(Signal)
    settled = aliased(SignalSettlement)
    settled_ids = select(settled.signal_id).where(
        settled.signal_id.in_(
            select(run_signal.id).where(_run_signals(run.id, run_signal))
        )
    )
    grouped: dict[tuple[str, str, str, int], dict[str, Any]] = {}
    for name, version, instrument_type, horizon, comparable, count in db.execute(
        select(
            StrategyVersion.name,
            StrategyVersion.version,
            Instrument.instrument_type,
            SignalSettlement.horizon,
            SignalSettlement.comparable,
            func.count(SignalSettlement.id),
        )
        .join(Signal, Signal.id == SignalSettlement.signal_id)
        .join(StrategyVersion, StrategyVersion.id == Signal.strategy_version_id)
        .join(Instrument, Instrument.id == Signal.instrument_id)
        .where(Signal.id.in_(settled_ids), actionable)
        .group_by(
            StrategyVersion.name,
            StrategyVersion.version,
            Instrument.instrument_type,
            SignalSettlement.horizon,
            SignalSettlement.comparable,
        )
    ):
        row = grouped.setdefault(
            (name, version, instrument_type, horizon),
            {
                "strategy": name,
                "version": version,
                "instrument_type": instrument_type,
                "horizon": horizon,
                "sample": 0,
                "comparable": 0,
                "incomparable": 0,
            },
        )
        row["sample"] += count
        row["comparable" if comparable else "incomparable"] += count
    return _backtest_summary(run, grouped, zero_actionable)


ABANDONED_AT_BACKTEST_START = (
    "abandoned: still running when the next canonical backtest started,"
    " which holds maintenance mode alone"
)
ABANDONED_AT_DAILY_START = (
    "abandoned: still running when a daily started with no maintenance hold;"
    " a canonical backtest runs only holding it"
)


def close_abandoned_backtests(
    db: Session, reason: str = ABANDONED_AT_BACKTEST_START
) -> list[int]:
    """Close the canonical backtest runs a dead process left ``running`` (#484).

    A canonical backtest runs only through ``worker.cli backtest``, which holds
    maintenance mode (``worker.job.MaintenanceHold``: one backfill or backtest at
    a time), so a canonical run still ``running`` when another one starts, or
    when a daily starts with no maintenance marker (#581,
    ``schedule_runs.close_abandoned_backtests_at_daily_start``), has no process
    left; run 2286 was ended by the OOM killer.  It is closed as the other jobs
    close theirs: ``failed`` with an ``abandoned:`` error (``reason`` says which
    start found it).  Research runs (``:research:`` keys) run on copies outside
    that hold and are never closed here.
    """

    now = utcnow()
    rows = db.scalars(
        select(IngestionRun)
        .where(
            IngestionRun.run_type == "backtest",
            IngestionRun.status == "running",
            IngestionRun.request_key.like(f"{BACKTEST_REQUEST_PREFIX}:%"),
            IngestionRun.request_key.not_like("%:research:%"),
        )
        .order_by(IngestionRun.id)
    ).all()
    for row in rows:
        row.status = "failed"
        row.error = reason
        row.finished_at = now
    if rows:
        db.commit()
    return [row.id for row in rows]


class BacktestPaused(RuntimeError):
    """A research backtest stopped by its ``should_stop`` check after a commit."""


def _pause_if(should_stop: Callable[[], str | None] | None) -> None:
    reason = should_stop() if should_stop is not None else None
    if reason:
        raise BacktestPaused(reason)


def _track_backtest_signals(
    db: Session,
    run_id: int,
    evaluation_cutoff: date,
    should_stop: Callable[[], str | None] | None = None,
) -> tuple[int, int, int, int]:
    """Track a backtest run's signals one committed batch at a time.

    Returns the signal, evaluation, settlement and non-actionable counts;
    ``should_stop`` is asked after each batch's commit.
    """

    # A LIKE, not _run_signals: SQLite then walks the rowid from last_id, where
    # the key range would sort all of the run's signals for every batch.
    prefix = f"backtest-{run_id}-%"
    signals = evaluations = settlements = zero_actionable = 0
    last_id = 0
    while True:
        batch = db.scalars(
            select(Signal)
            .where(Signal.signal_key.like(prefix), Signal.id > last_id)
            .order_by(Signal.id)
            .limit(BACKTEST_TRACKING_BATCH)
        ).all()
        if not batch:
            return signals, evaluations, settlements, zero_actionable
        for signal in batch:
            if not (signal.rule_evidence_json or {}).get("actionable"):
                zero_actionable += 1
                continue
            current_evaluations, current_settlements = _evaluate_signal_tracking(
                db, signal, evaluation_cutoff=evaluation_cutoff
            )
            evaluations += current_evaluations
            settlements += current_settlements
        signals += len(batch)
        last_id = batch[-1].id
        db.commit()
        _pause_if(should_stop)


def backtest(
    start_date: date,
    end_date: date,
    *,
    force: bool = False,
    registry: Mapping[str, Strategy] | None = None,
    should_stop: Callable[[], str | None] | None = None,
) -> dict[str, Any]:
    """Replay canonical fixed-version rules with a strict daily as-of cutoff.

    ``registry`` replaces REGISTRY only for a research run on an isolated
    database (``app.strategies.ablation``, ``tools/research``): its strategies
    are evaluated and their StrategyVersion rows written, and the request key
    names them so the run never reuses or is reused as a canonical run.

    Every run commits as it goes (#318, canonical too since #484): after the
    features, after each score date, and after each tracking batch, so memory
    and the WAL stay one session's size.  A failed run keeps what it committed;
    a rerun with the same range overwrites it with the result of one
    uninterrupted run.  A research run asks ``should_stop`` after each of those
    commits; a reason stops it as a failed run (``BacktestPaused``) that a rerun
    completes.  Without ``registry`` it is never asked.

    A canonical run first closes the canonical runs left ``running``
    (``close_abandoned_backtests``) and lists their ids in ``abandoned_runs``.
    """

    if start_date > end_date:
        raise ValueError("backtest start date must not be after end date")
    init_db()
    _MARGIN_LIST_CACHE.clear()
    request_key = (
        f"{BACKTEST_REQUEST_PREFIX}:{BACKTEST_TRACKING_VERSION}:"
        f"{start_date.isoformat()}:{end_date.isoformat()}"
    )
    if registry is not None:
        request_key += ":research:" + ",".join(registry)
    with SessionLocal() as db:
        # Before the request key is read: a killed run of this same range is
        # closed too, then retried in place like any failed run.
        abandoned = close_abandoned_backtests(db) if registry is None else None

        def finish(summary: dict[str, Any]) -> dict[str, Any]:
            if abandoned is not None:
                summary["abandoned_runs"] = abandoned
            return summary

        run = db.scalar(
            select(IngestionRun).where(IngestionRun.request_key == request_key)
        )
        if run and run.status == "success" and not force:
            summary = _summarize_backtest_run(db, run)
            summary["idempotent_reuse"] = True
            return finish(summary)
        if not run:
            run = IngestionRun(
                run_type="backtest",
                source="technical_backtest",
                run_date=end_date,
                status="running",
                request_key=request_key,
                started_at=utcnow(),
            )
            db.add(run)
            db.flush()
        else:
            run.run_type = "backtest"
            run.source = "technical_backtest"
            run.run_date = end_date
            run.status = "running"
            run.records = 0
            run.error = None
        # Persist the audit row before doing any work that may fail.  A
        # rollback during the first failed execution must not erase the run
        # itself, otherwise there is no durable failed audit record to
        # inspect or resume by request_key.
        metadata: dict[str, Any] = {
            "workflow": "technical_backtest_v1",
            "tracking_version": BACKTEST_TRACKING_VERSION,
            "tracking_rules": TRACKING_RULES,
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "data_cutoff": f"T close through {end_date.isoformat()} 13:30 Asia/Taipei",
            "execution": "signal at T close; earliest fill T+1; settlement T+5/T+20",
            "signal_confidence_semantics": dict(SIGNAL_CONFIDENCE_SEMANTICS),
        }
        if registry is not None:
            metadata["research_registry"] = list(registry)
        run.metadata_json = metadata
        db.commit()
        try:
            strategies = _ensure_strategies(db, registry)
            metadata["strategy_versions"] = {
                key: {
                    "name": strategy.name,
                    "version": strategy.version,
                    "canonical_config_snapshot": strategy.canonical_config_snapshot,
                }
                for key, strategy in strategies.items()
            }
            run.metadata_json = metadata
            db.commit()
            instruments = db.scalars(
                select(Instrument).where(
                    Instrument.instrument_type.in_({"stock", "etf", "ipo"}),
                    Instrument.status == "active",
                )
            ).all()
            for instrument in instruments:
                _calculate_features(db, instrument, as_of_date=end_date)
            # The application session intentionally disables autoflush.  Make
            # derived as-of features visible to the subsequent group/signal
            # queries before replaying each score date.
            db.flush()
            # Commit as it goes so the transaction (the WAL) and the session
            # stay one score date's size; a failed run keeps what it committed.
            db.commit()
            score_dates = taiwan_bar_dates(db, start_date, end_date)
            metadata["score_session_count"] = len(score_dates)
            metadata["as_of_rule"] = (
                "all feature/group inputs are bounded by score_date"
            )
            # The JSON column does not track in-place changes, and with
            # expire_on_commit=False its committed value is this same mutated
            # dict, so even a new equal dict would not be written.
            run.metadata_json = dict(metadata)
            flag_modified(run, "metadata_json")
            db.commit()
            signal_count = 0
            for score_date in score_dates:
                _calculate_group_scores(db, score_date)
                db.flush()
                signal_count += _generate_signals(
                    db,
                    score_date,
                    strategies,
                    namespace=f"backtest-{run.id}",
                    registry=registry,
                )
                db.flush()
                db.commit()
                _pause_if(should_stop)
            # Tracking reads the run's signals back one batch at a time
            # instead of all at once (a year is over a million rows, #484).
            (
                signal_count,
                evaluations,
                settlements,
                zero_actionable_count,
            ) = _track_backtest_signals(db, run.id, end_date, should_stop)
            run.status = "success"
            run.records = signal_count
            run.data_as_of = end_date.isoformat()
            run.metadata_json = {
                **metadata,
                "signals": signal_count,
                "evaluations": evaluations,
                "settlements": settlements,
                "zero_actionable_count": zero_actionable_count,
            }
            run.metadata_json["assessment"] = _backtest_assessment(
                run.metadata_json,
                status="success",
            )
            run.finished_at = utcnow()
            db.commit()
            return finish(_summarize_backtest_run(db, run))
        except Exception as exc:
            db.rollback()
            failed = db.get(IngestionRun, run.id)
            if failed:
                failed.status = "failed"
                failed.error = f"{type(exc).__name__}: {exc}"
                failed.metadata_json = {
                    **metadata,
                    "assessment": "failed",
                    "zero_actionable_count": 0,
                }
                failed.finished_at = utcnow()
                db.commit()
            return finish(
                {
                    "run": {
                        "id": run.id,
                        "status": "failed",
                        "request_key": request_key,
                        "assessment": "failed",
                        "zero_actionable_count": 0,
                    },
                    "groups": [],
                    "assessment": "failed",
                    "zero_actionable_count": 0,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )


def run_daily(
    end_date: date | None = None,
    *,
    months_back: int = 0,
    trigger: str = "manual",
    force: bool = False,
    catchup_sessions: int | None = None,
) -> dict[str, Any]:
    """catchup -> collect -> analyze -> evaluate -> candidates -> indicators, logged in schedule_runs."""

    from worker.schedule_runs import (
        CATCHUP_SESSIONS,
        run_daily_job,
    )  # imports this module

    return run_daily_job(
        end_date,
        months_back=months_back,
        trigger=trigger,
        force=force,
        catchup_sessions=CATCHUP_SESSIONS
        if catchup_sessions is None
        else catchup_sessions,
    )
