"""Product-layer decision summaries.

The functions in this module consume persisted canonical signals and official
data.  They do not create or alter strategy rules; their job is to make the
two per-strategy results legible as one auditable action card while preserving
conflicts and data-quality blockers.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Callable, Iterable

from sqlalchemy import Select, and_, desc, exists, func, select
from sqlalchemy.orm import Session, aliased, defer

from .coverage import verified_taiex_sessions
from .market_change import no_close_status
from .decision_market_reads import (
    DecisionMarketRead,
    load_decision_market_reads,
    market_read_status,
)
from .config import MAX_GROUP_CANDIDATES
from .domain import (
    ETF_CATEGORIES,
    STRATEGY_LEVELS_VERSION,
    RuleEvaluation,
    signal_confidence_semantics,
)
from .latest_rows import ranked_ids
from .level_semantics import (
    build_level_semantics,
    build_stop_price_semantics,
    utc_now_iso,
)
from .gap_reasons import data_gap_reasons
from .presentation import display_action_label, display_reason, primary_reason
from .product_time import build_action_product_time, build_signal_product_time
from .portfolio_values import read_portfolio_value
from .candidate_runs import read_run as read_candidate_run
from .margin_lists import NOT_APPLICABLE as MARGIN_NOT_APPLICABLE
from .margin_zero_base import STATES as MARGIN_ZERO_BASE_STATES
from .signal_versions import readable_signal
from .strategies import REGISTRY, current_strategy, registry_key
from .strategies import levels as level_rules
from .units import position_held
from .trading_halts import halt_dict, halted_sessions, load_halts
from .models import (
    ChipSnapshot,
    DailyCandidate,
    DataQuality,
    Event,
    GroupDailyScore,
    GroupMembership,
    IngestionRun,
    Instrument,
    MarketBar,
    NoTradeDay,
    PortfolioPosition,
    Signal,
    StrategyLevel,
    StrategyVersion,
    ThemeGroup,
)


# Chip rows per instrument a decision context keeps (newest first).
CONTEXT_CHIP_ROWS = 120
# Calendar days of official no-trade days (#454) a decision reads back: more
# than the 120 verified sessions the coverage counts against.
NO_TRADE_LOOKBACK_DAYS = 200

ACTION_LABELS = {
    "conditional_entry": "條件進場",
    "wait_breakout": "等待突破",
    "wait_pullback": "等待回踩",
    "hold_observe": "持有觀察",
    "reduce_exit": "減碼／退場",
    "data_insufficient": "資料不足",
    "no_condition": "暫無條件",
    "manual_review": "需人工判讀",
}


def _finite(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _same_adjustment_basis(left: DecisionMarketRead, right: DecisionMarketRead) -> bool:
    """Check that two closes can be compared without inventing an adjustment.

    MarketBar keeps both raw ``close`` and the persisted ``adj_close``.  The
    ratio is a compact basis marker for feeds that provide an adjusted close;
    if either side cannot establish the same ratio, the product deliberately
    withholds a percentage change.
    """

    left_close = _finite(left.close)
    right_close = _finite(right.close)
    left_adjusted = _finite(left.adj_close)
    right_adjusted = _finite(right.adj_close)
    if None in (left_close, right_close, left_adjusted, right_adjusted):
        return False
    if min(left_close, right_close, left_adjusted, right_adjusted) <= 0:
        return False
    left_ratio = _finite(left_adjusted / left_close)
    right_ratio = _finite(right_adjusted / right_close)
    if left_ratio is None or right_ratio is None or min(left_ratio, right_ratio) <= 0:
        return False
    return math.isclose(
        left_ratio,
        right_ratio,
        rel_tol=1e-9,
        abs_tol=1e-9,
    )


def _trusted_bar_for_display(row: DecisionMarketRead) -> bool:
    source = str(row.source or "").casefold()
    return bool(source) and not any(
        token in source for token in ("legacy", "demo", "fake")
    )


def _verified_adjacent_change(
    db: Session,
    instrument: Instrument,
    bar: DecisionMarketRead | None,
    bars: list[DecisionMarketRead],
    as_of: date | None,
) -> tuple[float | None, float | None, float | None, str]:
    """Return a change only for the previous verified TAIEX session.

    A bar immediately before the current row is not enough: a holiday,
    suspension, missing row, or adjustment-basis change must result in the
    explicit ``unverified`` UI state.  The last item is the change status of
    ``market_change.adjacent_change`` (#475): ``known``, ``missing`` (no
    traded bar), ``first_trading_day`` / ``no_previous_close`` when the stock
    has no traded close on the previous session (``no_close_status``), or
    ``unverified``.
    """

    if (
        bar is None
        or not bar.core_valid
        or not as_of
        or not _trusted_bar_for_display(bar)
        or bar.is_suspended
    ):
        return None, None, None, "missing"
    current_close = _finite(bar.close)
    if current_close is None or current_close <= 0:
        return None, None, None, "missing"
    session_cache = db.info.setdefault("_decision_taiex_dates", {})
    session_key = bar.trading_date.isoformat()
    cutoff_sessions = session_cache.get(as_of.isoformat(), [])
    if session_key not in session_cache and bar.trading_date in cutoff_sessions[1:]:
        # A bar older than the cutoff (#1664): the cutoff's sessions hold the
        # bar's day and the session before it, which is all that is read
        # below, so the verified sessions are not read again for its day.
        sessions = cutoff_sessions
    else:
        if session_key not in session_cache:
            session_cache[session_key] = verified_taiex_sessions(
                db,
                end_date=bar.trading_date,
                require_provenance=True,
                limit=120,
            )
        sessions = session_cache[session_key]
    try:
        index = sessions.index(bar.trading_date)
    except ValueError:
        return None, None, None, "unverified"
    if index <= 0:
        return None, None, None, "unverified"
    previous_date = sessions[index - 1]
    previous = next((row for row in bars if row.trading_date == previous_date), None)
    if previous is None or (
        previous.is_suspended is True and previous.source == bar.source
    ):
        # The same rule as the candidate and theme member ``market`` (#475).
        status = no_close_status(
            db,
            bar.source,
            previous_date,
            instrument.listing_date,
            db.info.setdefault("_decision_source_days", {}),
        )
        return None, None, None, status
    if (
        not previous.core_valid
        or previous.is_suspended
        or not _trusted_bar_for_display(previous)
    ):
        return None, None, None, "unverified"
    previous_close = _finite(previous.close)
    if (
        previous_close is None
        or previous_close <= 0
        or not _same_adjustment_basis(previous, bar)
    ):
        return None, None, None, "unverified"
    change = current_close - previous_close
    percent = _finite(change / previous_close)
    if _finite(change) is None or percent is None:
        return None, None, None, "unverified"
    return previous_close, change, percent, "known"


def _date_from_as_of(value: str | date | datetime | None) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def latest_official_run(db: Session) -> IngestionRun | None:
    """The newest successful official collect run: the pages' data date.

    Only "success" counts (Issue #249).  "skipped" (a verified no-data day such
    as a market holiday), "failed" and "running" have no data date, so the
    newest of those would blank every page.  "partial" has bars but analyze
    does not run on it, so it has no scores or signals; before #466 it was
    usually the 18:30 collect before the margin data was published, which the
    21:30 rerun turned into "success" (now a 21:30 partial waits for the 23:00
    retry).
    """

    # Sort ids only, then load the one row: sorting whole rows carries every
    # run's metadata_json (about 100 MB on the production copy, 2.4 s, #278).
    run_id = db.scalar(
        select(IngestionRun.id)
        .where(
            IngestionRun.run_type == "collect",
            IngestionRun.source == "official",
            IngestionRun.status == "success",
            IngestionRun.data_as_of.is_not(None),
        )
        .order_by(desc(IngestionRun.updated_at), desc(IngestionRun.id))
        .limit(1)
    )
    # The run's metadata_json is not read by the pages and is large (9.9 MB on
    # the production copy's latest collect); it loads only if accessed (#462).
    return (
        db.get(IngestionRun, run_id, options=[defer(IngestionRun.metadata_json)])
        if run_id is not None
        else None
    )


def latest_official_as_of(db: Session) -> tuple[IngestionRun | None, date | None]:
    cache = db.info.setdefault("_decision_official", {})
    if "value" in cache:
        return cache["value"]
    run = latest_official_run(db)
    value = (run, _date_from_as_of(run.data_as_of if run else None))
    cache["value"] = value
    return value


def newest_chip_ids(ids: Iterable[int], as_of: date | None, limit: int) -> Select[Any]:
    """``SELECT id`` of each instrument's newest LIMIT chip rows on or before AS_OF.

    The rows a ``ROW_NUMBER()`` over ``trading_date DESC, id DESC`` per
    instrument keeps (``latest_rows.ranked_ids``, #462), found per asked
    instrument on the (instrument_id, trading_date) index alone
    (``uq_chip_snapshot_day``, whose rowid is the id): the window read every
    chip row of the page's instruments from the table, about 30 x 560 rows of
    a directory page (#1724). ``instruments`` only lists the asked ids; a chip
    row always names an instrument (foreign key).
    """

    newest = aliased(ChipSnapshot)
    kept = aliased(ChipSnapshot)
    per_instrument = (
        select(newest.id)
        .where(newest.instrument_id == Instrument.id)
        .order_by(desc(newest.trading_date), desc(newest.id))
        .limit(limit)
        .correlate(Instrument)
    )
    if as_of:
        per_instrument = per_instrument.where(newest.trading_date <= as_of)
    return (
        select(kept.id)
        .select_from(Instrument)
        .join(kept, kept.id.in_(per_instrument))
        .where(Instrument.id.in_(list(ids)))
    )


def _prepare_decision_context(
    db: Session,
    as_of: date | None,
    instrument_ids: Iterable[int],
) -> dict[str, Any]:
    """Batch-load the read-only context shared by a page of action cards."""

    ids = {int(item_id) for item_id in instrument_ids}
    key = as_of.isoformat() if as_of else "none"
    contexts = db.info.setdefault("_decision_contexts", {})
    existing = contexts.get(key)
    if existing is not None and ids.issubset(existing["instrument_ids"]):
        return existing
    # A larger later request replaces the context for this as-of date.  This
    # keeps direct single-instrument calls and paged API calls compatible.
    instrument_rows = (
        db.scalars(select(Instrument).where(Instrument.id.in_(ids))).all()
        if ids
        else []
    )
    bars_by_instrument, unlocated_bars_by_instrument = load_decision_market_reads(
        db, ids, as_of
    )

    chips_by_instrument: dict[int, list[ChipSnapshot]] = defaultdict(list)
    if ids:
        # Each instrument's newest 120 chip rows only; loading the whole history
        # and keeping 120 hydrated about 12,000 rows per action page (#462).
        chip_order = (desc(ChipSnapshot.trading_date), desc(ChipSnapshot.id))
        for row in db.scalars(
            select(ChipSnapshot)
            .where(ChipSnapshot.id.in_(newest_chip_ids(ids, as_of, CONTEXT_CHIP_ROWS)))
            .order_by(ChipSnapshot.instrument_id, *chip_order)
        ).all():
            chips_by_instrument[row.instrument_id].append(row)

    signals_by_instrument: dict[int, dict[str, Signal]] = defaultdict(dict)
    strategy_versions_by_instrument: dict[int, dict[str, StrategyVersion]] = (
        defaultdict(dict)
    )
    if ids:
        signal_filter: tuple[Any, ...] = (
            StrategyVersion.id == Signal.strategy_version_id,
            Signal.instrument_id.in_(ids),
            readable_signal(),
        )
        if as_of:
            signal_filter += (Signal.signal_date <= as_of,)
        signal_order = (desc(Signal.signal_date), desc(Signal.id))
        # Only each (instrument, version)'s newest readable signal is loaded:
        # the newest per strategy below is the newest of those.  Loading every
        # signal of the page was about 2,700 rows and 0.9 s of a 30-stock
        # directory page on the production copy (#1664).
        signal_query = (
            select(Signal, StrategyVersion)
            .join(StrategyVersion, StrategyVersion.id == Signal.strategy_version_id)
            .where(
                Signal.id.in_(
                    ranked_ids(
                        Signal.id,
                        partition_by=(Signal.instrument_id, Signal.strategy_version_id),
                        order_by=signal_order,
                        where=signal_filter,
                    )
                )
            )
        )
        for signal, strategy_version in db.execute(
            signal_query.order_by(*signal_order)
        ).all():
            # A superseded version's signal is read as its successor (#392).
            strategy_key = registry_key(strategy_version.name)
            if strategy_key is not None:
                signals_by_instrument[signal.instrument_id].setdefault(
                    strategy_key, signal
                )
                strategy_versions_by_instrument[signal.instrument_id].setdefault(
                    strategy_key, strategy_version
                )

    groups_by_instrument: dict[
        int, list[tuple[ThemeGroup, GroupDailyScore, GroupMembership]]
    ] = defaultdict(list)
    if ids:
        group_query = (
            select(ThemeGroup, GroupDailyScore, GroupMembership)
            .join(GroupDailyScore, GroupDailyScore.group_id == ThemeGroup.id)
            .join(GroupMembership, GroupMembership.group_id == ThemeGroup.id)
            .where(
                ThemeGroup.active.is_(True),
                GroupMembership.instrument_id.in_(ids),
                GroupMembership.valid_from <= (as_of or date.max),
                (
                    GroupMembership.valid_to.is_(None)
                    | (GroupMembership.valid_to >= (as_of or date.max))
                ),
                GroupDailyScore.trading_date <= (as_of or date.max),
                # The first row per (instrument, group) below is the group's
                # newest score, so older scores are not read: their
                # details_json (about 37 KB each) was most of this page's JSON
                # decoding (#462).
                GroupDailyScore.id.in_(
                    ranked_ids(
                        GroupDailyScore.id,
                        partition_by=GroupDailyScore.group_id,
                        order_by=(
                            desc(GroupDailyScore.trading_date),
                            desc(GroupDailyScore.id),
                        ),
                        where=(GroupDailyScore.trading_date <= (as_of or date.max),),
                    )
                ),
            )
            .order_by(desc(GroupDailyScore.trading_date), desc(GroupDailyScore.id))
        )
        seen_groups: set[tuple[int, str]] = set()
        for group, score, membership in db.execute(group_query).all():
            marker = (membership.instrument_id, group.id)
            if marker in seen_groups:
                continue
            seen_groups.add(marker)
            groups_by_instrument[membership.instrument_id].append(
                (group, score, membership)
            )

    quality_by_key: dict[str, DataQuality] = {}
    # DataQuality is also the audit store for every daily ingestion domain and
    # can therefore be much larger than the action page.  The decision
    # summary only needs instrument-level rows for this page; loading the
    # entire 160k-row table here made an otherwise batched action request spend
    # seconds hydrating unrelated JSON blobs.
    # Only each key's newest row is used, so only that row is loaded: the
    # whole history was about 13,700 rows (two JSON columns each) per action
    # page on the production copy (#462).
    quality_keys = [f"{row.exchange}:{row.symbol}" for row in instrument_rows]
    if quality_keys:
        quality_filter: tuple[Any, ...] = (
            DataQuality.entity_type == "instrument",
            DataQuality.entity_key.in_(quality_keys),
        )
        if as_of:
            quality_filter += (DataQuality.as_of_date <= as_of,)
        quality_order = (desc(DataQuality.as_of_date), desc(DataQuality.id))
        for row in db.scalars(
            select(DataQuality)
            .where(
                DataQuality.id.in_(
                    ranked_ids(
                        DataQuality.id,
                        partition_by=DataQuality.entity_key,
                        order_by=quality_order,
                        where=quality_filter,
                    )
                )
            )
            .order_by(*quality_order)
        ).all():
            quality_by_key.setdefault(row.entity_key, row)

    positions_by_instrument: dict[int, PortfolioPosition] = {}
    if ids:
        for row in db.scalars(
            select(PortfolioPosition).where(PortfolioPosition.instrument_id.in_(ids))
        ).all():
            positions_by_instrument.setdefault(row.instrument_id, row)

    events_by_instrument: dict[int, list[Event]] = defaultdict(list)
    if ids:
        event_query = select(Event).where(Event.instrument_id.in_(ids))
        if as_of:
            event_query = event_query.where(Event.event_date <= as_of)
        for row in db.scalars(
            event_query.order_by(desc(Event.event_date), desc(Event.id))
        ).all():
            events_by_instrument[row.instrument_id].append(row)

    no_trade_by_instrument: dict[int, set[date]] = defaultdict(set)
    if ids:
        no_trade_query = select(
            NoTradeDay.instrument_id, NoTradeDay.trading_date
        ).where(NoTradeDay.instrument_id.in_(ids))
        if as_of:
            no_trade_query = no_trade_query.where(
                NoTradeDay.trading_date <= as_of,
                NoTradeDay.trading_date
                >= as_of - timedelta(days=NO_TRADE_LOOKBACK_DAYS),
            )
        for instrument_id, trading_date in db.execute(no_trade_query).all():
            no_trade_by_instrument[instrument_id].add(trading_date)
    # Official stops of trading (Issue #582) overlapping the same lookback.
    halts_by_instrument = load_halts(
        db,
        ids,
        as_of - timedelta(days=NO_TRADE_LOOKBACK_DAYS) if as_of else None,
        as_of,
    )

    context = {
        "instrument_ids": ids,
        "bars_by_instrument": bars_by_instrument,
        "unlocated_bars_by_instrument": unlocated_bars_by_instrument,
        "chips_by_instrument": chips_by_instrument,
        "signals_by_instrument": signals_by_instrument,
        "strategy_versions_by_instrument": strategy_versions_by_instrument,
        "groups_by_instrument": groups_by_instrument,
        "quality_by_key": quality_by_key,
        "positions_by_instrument": positions_by_instrument,
        "events_by_instrument": events_by_instrument,
        "no_trade_by_instrument": no_trade_by_instrument,
        "halts_by_instrument": halts_by_instrument,
        "instruments": {row.id: row for row in instrument_rows},
    }
    contexts[key] = context
    return context


def _latest_bar(
    db: Session, instrument_id: int, as_of: date | None
) -> DecisionMarketRead | None:
    context = db.info.get("_decision_contexts", {}).get(
        as_of.isoformat() if as_of else "none"
    )
    if context and instrument_id in context["instrument_ids"]:
        rows = context["bars_by_instrument"].get(instrument_id, [])
        return context["unlocated_bars_by_instrument"].get(instrument_id) or (
            rows[0] if rows else None
        )
    rows_by_id, unlocated = load_decision_market_reads(
        db, [instrument_id], as_of, limit=1
    )
    rows = rows_by_id[instrument_id]
    return unlocated.get(instrument_id) or (rows[0] if rows else None)


def _bars(
    db: Session, instrument_id: int, as_of: date | None, limit: int = 120
) -> list[DecisionMarketRead]:
    context = db.info.get("_decision_contexts", {}).get(
        as_of.isoformat() if as_of else "none"
    )
    if context and instrument_id in context["instrument_ids"]:
        return list(
            reversed(context["bars_by_instrument"].get(instrument_id, [])[:limit])
        )
    rows_by_id, _unlocated = load_decision_market_reads(
        db, [instrument_id], as_of, limit=limit
    )
    return list(reversed(rows_by_id[instrument_id]))


def _instrument_coverage(
    db: Session,
    instrument: Instrument,
    as_of: date | None,
    bars: list[DecisionMarketRead],
) -> dict[str, Any]:
    """Return as-of effective bar/chip gaps for product decisions.

    The calculation uses verified TAIEX dates as the session denominator and
    applies the instrument listing date before measuring 20/60-day readiness.
    It intentionally does not use calendar days or the number of rows in a
    broad market scan.
    """

    def unknown_coverage() -> dict[str, Any]:
        return {
            "coverage_status": "unknown",
            "verified_taiex_sessions": None,
            "eligible_sessions": None,
            "effective_bar_sessions": None,
            "effective_chip_sessions": None,
            "missing_bars_to_20": None,
            "missing_bars_to_60": None,
            "missing_chips_to_20": None,
            "missing_chips_to_60": None,
            "missing_bar_dates_to_20": [],
            "missing_bar_dates_to_60": [],
            "missing_chip_dates_to_20": [],
            "missing_chip_dates_to_60": [],
            "no_trade_dates_to_20": [],
            "no_trade_dates_to_60": [],
            "suspended_dates_to_60": [],
            "quote_not_listed_dates_to_60": [],
            "invalid_bar_dates_to_60": [],
            "halted_dates_to_60": [],
            "halt_periods_to_60": [],
            "coverage_reasons": ["coverage_baseline_unknown"],
            "ipo_stage": None,
        }

    if not as_of:
        return unknown_coverage()

    cache = db.info.setdefault("_decision_taiex_dates", {})
    cache_key = as_of.isoformat()
    if cache_key not in cache:
        cache[cache_key] = verified_taiex_sessions(
            db,
            end_date=as_of,
            require_provenance=True,
            limit=120,
        )
    sessions = list(dict.fromkeys(cache[cache_key]))
    if not sessions:
        return unknown_coverage()
    eligible_sessions = [
        trading_date
        for trading_date in sessions
        if instrument.listing_date is None or trading_date >= instrument.listing_date
    ]
    bar_dates = {
        row.trading_date
        for row in bars
        if row.core_valid
        and (
            instrument.listing_date is None
            or row.trading_date >= instrument.listing_date
        )
    }
    # Sessions with a stored bar the decision cannot use (#511 review): a
    # reason only, they stay missing bars.
    invalid_bar_days = (
        {
            row.trading_date
            for row in bars
            if row.trading_date is not None and not row.core_valid
        }
        & set(eligible_sessions)
    ) - bar_dates
    context = db.info.get("_decision_contexts", {}).get(as_of.isoformat())
    if context and instrument.id in context["instrument_ids"]:
        chip_dates = {
            row.trading_date
            for row in context["chips_by_instrument"].get(instrument.id, [])
        }
    else:
        chip_dates = set(
            db.scalars(
                select(ChipSnapshot.trading_date)
                .where(
                    ChipSnapshot.instrument_id == instrument.id,
                    ChipSnapshot.trading_date <= as_of,
                )
                .order_by(desc(ChipSnapshot.trading_date), desc(ChipSnapshot.id))
                .limit(120)
            ).all()
        )
    bar_dates &= set(eligible_sessions)
    chip_dates &= set(eligible_sessions)
    suspension_cache = db.info.setdefault("_decision_suspension_dates", {})
    if instrument.id not in suspension_cache:
        if context and instrument.id in context["instrument_ids"]:
            event_rows = context["events_by_instrument"].get(instrument.id, [])
        else:
            event_rows = db.scalars(
                select(Event).where(
                    Event.instrument_id == instrument.id,
                    Event.event_date <= as_of,
                )
            ).all()
        suspension_cache[instrument.id] = _suspended_sessions(event_rows, sessions)
    suspension_dates = set(suspension_cache[instrument.id])
    if context and instrument.id in context["instrument_ids"]:
        no_trade_days = set(context["no_trade_by_instrument"].get(instrument.id, ()))
    else:
        no_trade_days = set(
            db.scalars(
                select(NoTradeDay.trading_date).where(
                    NoTradeDay.instrument_id == instrument.id,
                    NoTradeDay.trading_date <= as_of,
                    NoTradeDay.trading_date >= sessions[0],
                )
            ).all()
        )
    # A day with a bar outranks a no-trade row (#454); the row only explains a
    # missing bar, it never counts as one.
    no_trade_days = (no_trade_days & set(eligible_sessions)) - bar_dates
    # Sessions an official stop of trading covers (Issue #582); a bar of the
    # day outranks it.  A reason only: the bar counts below do not change.
    if context and instrument.id in context["instrument_ids"]:
        halt_rows = context["halts_by_instrument"].get(instrument.id, [])
    else:
        halt_rows = load_halts(db, [instrument.id], sessions[0], as_of).get(
            instrument.id, []
        )
    halt_by_day = {
        day: row
        for day, row in halted_sessions(halt_rows, eligible_sessions).items()
        if day not in bar_dates
    }
    halt_days = set(halt_by_day)
    missing_bars: dict[str, int] = {}
    missing_chips: dict[str, int] = {}
    missing_bar_dates: dict[str, list[str]] = {}
    missing_chip_dates: dict[str, list[str]] = {}
    no_trade_dates: dict[str, list[str]] = {}
    for horizon in (20, 60):
        window = eligible_sessions[-horizon:]
        missing_bar_dates[horizon] = sorted(
            day.isoformat() for day in set(window) - bar_dates
        )
        no_trade_dates[horizon] = sorted(
            day.isoformat() for day in no_trade_days.intersection(window)
        )
        missing_chip_dates[horizon] = sorted(
            day.isoformat() for day in set(window) - chip_dates
        )
        missing_bars[horizon] = (
            max(0, horizon - len(bar_dates))
            if len(eligible_sessions) < horizon
            else len(missing_bar_dates[horizon])
        )
        missing_chips[horizon] = (
            max(0, horizon - len(chip_dates))
            if len(eligible_sessions) < horizon
            else len(missing_chip_dates[horizon])
        )
    reasons: list[str] = []
    if not sessions:
        reasons.append("missing_taiex")
    unlisted_dates: list[str] = []
    if missing_bars[20] or missing_bars[60]:
        # Why each short session is short (#511).  Only the reason changes;
        # the counts above, which the strategy readiness reads, do not.
        missing_days = {
            date.fromisoformat(item)
            for values in missing_bar_dates.values()
            for item in values
        }
        if len(eligible_sessions) < 60:
            # Listed after the 60-session window opened, whatever its type.
            reasons.append("listed_under_threshold")
        if missing_days & suspension_dates:
            reasons.append("suspended_or_no_trade")
        if missing_days & halt_days:
            # An official stop of trading (Issue #582), not a gap.
            reasons.append("capital_reduction_halt")
        if missing_days & no_trade_days:
            reasons.append("official_no_trade")
        if missing_days & invalid_bar_days:
            # A stored bar the decision cannot use (core_valid false): the
            # official table listed the stock, the stored values are unusable.
            reasons.append("bar_invalid")
        unexplained = (
            missing_days
            - suspension_dates
            - halt_days
            - no_trade_days
            - invalid_bar_days
        )
        unlisted = {
            day
            for day in unexplained
            if _exchange_has_bar(db, instrument.exchange, day)
        }
        unlisted_dates = sorted(day.isoformat() for day in unlisted)
        if unlisted:
            # The exchange's quote table of the day was stored (other stocks
            # have bars) but has no row for this one: no cause is inferred
            # (DATA_SOURCES 官方無成交日).
            reasons.append("quote_not_listed")
        if unexplained - unlisted:
            reasons.append("missing_bar_dates")
    if missing_chips[20] or missing_chips[60]:
        reasons.append("missing_chips")
    if instrument.instrument_type == "etf" and instrument.etf_category in {
        "bond",
        "leveraged",
        "inverse",
    }:
        reasons.append("etf_not_general_action_eligible")
    if instrument.instrument_type == "ipo":
        ipo_stage = (
            "not_observable"
            if len(bar_dates) < 20
            else "observation_only"
            if len(bar_dates) < 60
            else "actionable_eligible"
        )
    else:
        ipo_stage = None
    return {
        "coverage_status": "verified",
        "verified_taiex_sessions": len(sessions),
        "eligible_sessions": len(eligible_sessions),
        "effective_bar_sessions": len(bar_dates),
        "effective_chip_sessions": len(chip_dates),
        "missing_bars_to_20": missing_bars[20],
        "missing_bars_to_60": missing_bars[60],
        "missing_chips_to_20": missing_chips[20],
        "missing_chips_to_60": missing_chips[60],
        "missing_bar_dates_to_20": missing_bar_dates[20],
        "missing_bar_dates_to_60": missing_bar_dates[60],
        "missing_chip_dates_to_20": missing_chip_dates[20],
        "missing_chip_dates_to_60": missing_chip_dates[60],
        "no_trade_dates_to_20": no_trade_dates[20],
        "no_trade_dates_to_60": no_trade_dates[60],
        "suspended_dates_to_60": sorted(
            item
            for item in missing_bar_dates[60]
            if date.fromisoformat(item) in suspension_dates
        ),
        "quote_not_listed_dates_to_60": [
            item for item in unlisted_dates if item in set(missing_bar_dates[60])
        ],
        "invalid_bar_dates_to_60": sorted(
            item
            for item in missing_bar_dates[60]
            if date.fromisoformat(item) in invalid_bar_days
        ),
        "halted_dates_to_60": sorted(
            item
            for item in missing_bar_dates[60]
            if date.fromisoformat(item) in halt_days
        ),
        "halt_periods_to_60": _halt_periods(
            halt_by_day, {date.fromisoformat(item) for item in missing_bar_dates[60]}
        ),
        "coverage_reasons": list(dict.fromkeys(reasons)),
        "ipo_stage": ipo_stage,
    }


def _halt_periods(
    halt_by_day: dict[date, Any], days: set[date]
) -> list[dict[str, Any]]:
    """The stops behind ``days``, oldest first, with their first and last session."""

    periods: dict[int, dict[str, Any]] = {}
    for day in sorted(set(halt_by_day) & days):
        row = halt_by_day[day]
        period = periods.setdefault(
            row.id, {**halt_dict(row), "first_session": day.isoformat()}
        )
        period["last_session"] = day.isoformat()
    return list(periods.values())


def _suspended_sessions(events: Iterable[Event], sessions: list[date]) -> set[date]:
    """Sessions an official suspension event covers, up to its resumption.

    A ``suspension`` event dates the first suspended session; the next
    ``resumption`` event of the same instrument ends it (that day trades
    again).  Without a resumption the suspension runs to the last session.
    """

    # On one day a resumption is read before a suspension: the earlier
    # suspension ends that day and the new one starts on it.
    order = {"resumption": 0, "suspension": 1}
    marks = sorted(
        (
            (event.event_date, kind)
            for event in events
            for kind in (_suspension_kind(event.event_type),)
            if kind is not None
        ),
        key=lambda item: (item[0], order[item[1]]),
    )
    suspended: set[date] = set()
    start: date | None = None
    for day, kind in marks:
        if kind == "suspension" and start is None:
            start = day
        elif kind == "resumption" and start is not None:
            suspended.update(item for item in sessions if start <= item < day)
            start = None
    if start is not None:
        suspended.update(item for item in sessions if item >= start)
    return suspended


def _suspension_kind(event_type: str | None) -> str | None:
    value = (event_type or "").casefold()
    if "resumption" in value or "恢復" in value:
        return "resumption"
    if "suspension" in value or "停牌" in value:
        return "suspension"
    return None


def _exchange_has_bar(db: Session, exchange: str, day: date) -> bool:
    """Whether ``exchange`` has a stored bar of any of its stocks on ``day``.

    One EXISTS per (exchange, day), asked only for a stock's unexplained
    missing sessions and cached per session (#511 review: no scan of the
    exchange's whole window on every stock page).
    """

    cache = db.info.setdefault("_decision_exchange_bar_days", {})
    key = (exchange, day)
    if key not in cache:
        cache[key] = bool(
            db.scalar(
                select(
                    exists().where(
                        MarketBar.instrument_id == Instrument.id,
                        Instrument.exchange == exchange,
                        Instrument.instrument_type != "index",
                        MarketBar.trading_date == day,
                    )
                )
            )
        )
    return cache[key]


def _exchange_has_chips(db: Session, exchange: str, day: date, group: str) -> bool:
    """Whether any ``exchange`` stock has a chip row with ``group``'s values on ``day``.

    ``group`` is ``institutional`` or ``margin``.  False means the official
    table of the day was not collected, not that it left one stock out.
    """

    cache = db.info.setdefault("_decision_exchange_chip_days", {})
    key = (exchange, day, group)
    if key not in cache:
        value = (
            ChipSnapshot.foreign_buy
            if group == "institutional"
            else ChipSnapshot.margin_balance
        )
        cache[key] = bool(
            db.scalar(
                select(
                    exists().where(
                        ChipSnapshot.instrument_id == Instrument.id,
                        Instrument.exchange == exchange,
                        ChipSnapshot.trading_date == day,
                        value.is_not(None),
                    )
                )
            )
        )
    return cache[key]


def _latest_strategy_signals(
    db: Session, instrument_id: int, as_of: date | None
) -> dict[str, Signal]:
    context = db.info.get("_decision_contexts", {}).get(
        as_of.isoformat() if as_of else "none"
    )
    if context and instrument_id in context["instrument_ids"]:
        return dict(context["signals_by_instrument"].get(instrument_id, {}))
    query = (
        select(Signal, StrategyVersion.name)
        .join(StrategyVersion, StrategyVersion.id == Signal.strategy_version_id)
        .where(Signal.instrument_id == instrument_id, readable_signal())
    )
    if as_of:
        query = query.where(Signal.signal_date <= as_of)
    rows = db.execute(query.order_by(desc(Signal.signal_date), desc(Signal.id))).all()
    result: dict[str, Signal] = {}
    for signal, name in rows:
        key = registry_key(name)
        if key is not None:
            result.setdefault(key, signal)
    return result


def _chips_complete(
    db: Session, instrument_id: int, as_of: date | None
) -> tuple[bool, list[str], list[ChipSnapshot]]:
    context = db.info.get("_decision_contexts", {}).get(
        as_of.isoformat() if as_of else "none"
    )
    if context and instrument_id in context["instrument_ids"]:
        rows = list(reversed(context["chips_by_instrument"].get(instrument_id, [])[:5]))
    else:
        query = select(ChipSnapshot).where(ChipSnapshot.instrument_id == instrument_id)
        if as_of:
            query = query.where(ChipSnapshot.trading_date <= as_of)
        rows = list(
            reversed(
                db.scalars(
                    query.order_by(
                        desc(ChipSnapshot.trading_date), desc(ChipSnapshot.id)
                    ).limit(5)
                ).all()
            )
        )
    missing: list[str] = []
    if len({row.trading_date for row in rows}) < 5:
        missing.append("institutional_flow_5d")
    for field in (
        "foreign_buy",
        "trust_buy",
        "dealer_buy",
        "margin_balance",
        "margin_change",
    ):
        if len(rows) < 5 or any(_finite(getattr(row, field)) is None for row in rows):
            missing.append(field)
    return not missing, list(dict.fromkeys(missing)), rows


def _recent_chip_rows(
    db: Session, instrument_id: int, as_of: date | None, limit: int = 10
) -> list[ChipSnapshot]:
    """The newest ``limit`` chip rows up to ``as_of``, for the gap reasons (#511)."""

    context = db.info.get("_decision_contexts", {}).get(
        as_of.isoformat() if as_of else "none"
    )
    if context and instrument_id in context["instrument_ids"]:
        return list(context["chips_by_instrument"].get(instrument_id, [])[:limit])
    query = select(ChipSnapshot).where(ChipSnapshot.instrument_id == instrument_id)
    if as_of:
        query = query.where(ChipSnapshot.trading_date <= as_of)
    return list(
        db.scalars(
            query.order_by(
                desc(ChipSnapshot.trading_date), desc(ChipSnapshot.id)
            ).limit(limit)
        ).all()
    )


def _effective_groups_for_instrument(
    db: Session, instrument_id: int, as_of: date | None
) -> list[tuple[ThemeGroup, GroupDailyScore, GroupMembership]]:
    if not as_of:
        return []
    context = db.info.get("_decision_contexts", {}).get(as_of.isoformat())
    if context and instrument_id in context["instrument_ids"]:
        return list(context["groups_by_instrument"].get(instrument_id, []))
    rows = db.execute(
        select(ThemeGroup, GroupDailyScore, GroupMembership)
        .join(GroupDailyScore, GroupDailyScore.group_id == ThemeGroup.id)
        .join(GroupMembership, GroupMembership.group_id == ThemeGroup.id)
        .where(
            ThemeGroup.active.is_(True),
            GroupMembership.instrument_id == instrument_id,
            GroupMembership.valid_from <= as_of,
            (GroupMembership.valid_to.is_(None) | (GroupMembership.valid_to >= as_of)),
            GroupDailyScore.trading_date <= as_of,
        )
        .order_by(desc(GroupDailyScore.trading_date), desc(GroupDailyScore.id))
    ).all()
    result: list[tuple[ThemeGroup, GroupDailyScore, GroupMembership]] = []
    seen: set[str] = set()
    for group, score, membership in rows:
        if group.id in seen:
            continue
        seen.add(group.id)
        result.append((group, score, membership))
    return result


def _qualified_groups_for_instrument(
    db: Session, instrument: Instrument, as_of: date | None
) -> list[tuple[ThemeGroup, GroupDailyScore, GroupMembership]]:
    result = []
    for group, score, membership in _effective_groups_for_instrument(
        db, instrument.id, as_of
    ):
        details = score.details_json or {}
        leaderboard = details.get("leaderboard")
        # ETF and company leaderboards are deliberately not mixed.  The group
        # score itself also has to be complete; a non-null score is not enough.
        expected_etf = instrument.instrument_type == "etf"
        if expected_etf != (group.group_type == "etf"):
            continue
        if score.data_quality != "complete" or (score.eligible_members or 0) < 3:
            continue
        if score.rank is None or details.get("benchmark") != "TAIEX":
            continue
        if expected_etf and leaderboard not in {None, "etf"}:
            continue
        if not expected_etf and leaderboard == "etf":
            continue
        result.append((group, score, membership))
    return result


def _signal_levels(signal: Signal, strategy_name: str) -> dict[str, float | None]:
    fields = REGISTRY[strategy_name].level_fields
    return {
        key: _finite(getattr(signal, fields[key])) if key in fields else None
        for key in (
            "trigger_price",
            "entry_low",
            "entry_high",
            "invalid_price",
            "target_1",
            "target_2",
        )
    }


def _risk_reward(signal: Signal, levels: dict[str, float | None]) -> float | None:
    evidence = signal.rule_evidence_json or {}
    candidates = [
        evidence.get("risk_reward"),
        evidence.get("risk_reward_ratio"),
        (evidence.get("levels") or {}).get("risk_reward")
        if isinstance(evidence.get("levels"), dict)
        else None,
    ]
    for candidate in candidates:
        value = _finite(candidate)
        if value is not None:
            return value
    entry = (
        levels.get("trigger_price")
        or levels.get("entry_high")
        or levels.get("entry_low")
    )
    stop = levels.get("invalid_price")
    target = levels.get("target_1")
    if (
        entry is None
        or stop is None
        or target is None
        or entry <= stop
        or target <= entry
    ):
        return None
    ratio = (target - entry) / (entry - stop)
    return ratio


def _strategy_result(
    signal: Signal | None,
    name: str,
    as_of: date | None,
    *,
    strategy_version: StrategyVersion | None = None,
    response_generated_at: str | None = None,
) -> dict[str, Any] | None:
    if not signal:
        return None
    levels = _signal_levels(signal, name)
    missing: list[str] = []
    if signal.data_quality != "complete":
        missing.append("signal_data_quality")
    if signal.status in {"data_incomplete", "invalid_levels"}:
        missing.append(signal.status)
    required_level_keys = REGISTRY[name].required_levels
    level_missing: list[str] = []
    for key in required_level_keys:
        value = levels.get(key)
        if value is None:
            level_missing.append(key)
    rr = _risk_reward(signal, levels)
    if rr is None or rr < 1.5:
        level_missing.append("risk_reward")
    # Observation is a valid, complete rule result even when the rule did not
    # produce a trigger/entry/target.  Those absent levels describe why there
    # is no waiting instruction; they are not missing source data.  Conditional
    # and incomplete results still treat the same fields as hard blockers.
    complete_observation = (
        signal.status == "observation" and signal.data_quality == "complete"
    )
    wait_missing = list(dict.fromkeys(level_missing)) if complete_observation else []
    if not complete_observation:
        missing.extend(level_missing)
    if (
        as_of
        and signal.data_cutoff
        and str(signal.data_cutoff)[:10] > as_of.isoformat()
    ):
        missing.append("data_cutoff")
    evidence = signal.rule_evidence_json or {}
    evidence_strategy_version = (
        evidence.get("strategy_version")
        if isinstance(evidence.get("strategy_version"), str)
        else None
    )
    # The signal's own strategy: a superseded version's signal is keyed by
    # its successor ``name`` but labelled as what it is (#392).
    stored_name = strategy_version.name if strategy_version else name
    confidence_semantics = signal_confidence_semantics(
        signal.confidence,
        evidence,
        strategy_name=stored_name,
        strategy_version=evidence_strategy_version,
    )
    level_semantics = build_level_semantics(
        strategy_name=stored_name,
        strategy_version=strategy_version.version if strategy_version else None,
        field_mapping=REGISTRY[name].level_fields,
        response_generated_at=response_generated_at,
    )
    product_time = build_signal_product_time(
        signal,
        response_generated_at=response_generated_at,
    )
    inputs = (
        evidence.get("inputs")
        if isinstance(evidence, dict) and isinstance(evidence.get("inputs"), dict)
        else {}
    )
    for field in (
        "group_excess_return_20d",
        "institutional_flow_to_turnover_ratio_5d",
        "margin_balance_change_ratio_5d",
    ):
        if field == "margin_balance_change_ratio_5d" and (
            inputs.get("margin_eligibility") == MARGIN_NOT_APPLICABLE
            or inputs.get("margin_zero_base") in MARGIN_ZERO_BASE_STATES
        ):
            # Not a margin-financing security, or a zero base judged by its
            # balances (#404): nothing is missing.
            continue
        if field in inputs and _finite(inputs.get(field)) is None:
            missing.append(field)
    return {
        "strategy": name,
        "signal_id": signal.id,
        "signal_key": signal.signal_key,
        "signal_date": signal.signal_date.isoformat(),
        "status": signal.status,
        "data_quality": signal.data_quality,
        "rationale": signal.rationale,
        "levels": levels,
        "risk_reward": rr,
        "confidence_semantics": confidence_semantics,
        "level_semantics": level_semantics,
        "product_time": product_time,
        "response_generated_at": product_time["response_generated_at"],
        "earliest_execution_date": signal.earliest_execution_date.isoformat()
        if signal.earliest_execution_date
        else None,
        "missing": list(dict.fromkeys(missing)),
        "wait_missing": wait_missing,
        "evidence": evidence,
    }


def _fewest_unmet(
    strategy_results: dict[str, dict[str, Any]],
) -> tuple[str, list[str]] | None:
    """The judged strategy with the fewest unmet short names, and those names.

    Reads only the signals' stored evaluation (``rule_evidence_json``), never
    ``strategy_levels``, so the summary is the same with or without that
    table (#277-B).  Ties keep REGISTRY order.
    """

    best: tuple[str, list[str]] | None = None
    for name, result in strategy_results.items():
        if result.get("status") != "observation" or result.get("data_quality") != (
            "complete"
        ):
            continue
        strategy = REGISTRY[name]
        evidence = result.get("evidence")
        judged = evidence.get(strategy.kind) if isinstance(evidence, dict) else None
        inputs = evidence.get("inputs") if isinstance(evidence, dict) else None
        bar_count = inputs.get("bar_count_60d") if isinstance(inputs, dict) else None
        if (
            not isinstance(judged, dict)
            or judged.get("state") != "rejected"
            or not isinstance(judged.get("reasons"), list)
            or type(bar_count) is not int
        ):
            continue
        evaluation = RuleEvaluation(False, "rejected", tuple(judged["reasons"]))
        labels = list(
            dict.fromkeys(
                strategy.short_label(item["code"]) or "研究條件需要人工核對"
                for item in level_rules.judged_conditions(
                    strategy, evaluation, bar_count=bar_count
                )
                if item["satisfied"] is False
            )
        )
        # Fewest short names, the N the line shows (#303 review L1); the
        # action list's tiers sort by condition count (action_tier_v1).
        if labels and (best is None or len(labels) < len(best[1])):
            best = (name, labels)
    return best


def _strategy_has_valid_levels(result: dict[str, Any] | None) -> bool:
    return bool(
        result
        and not result.get("missing")
        and result.get("status") in {"conditional", "observation"}
        and (result.get("status") != "observation" or not result.get("wait_missing"))
    )


def _strategy_is_actionable(result: dict[str, Any] | None) -> bool:
    """Return whether one persisted strategy can drive an action card.

    A strategy result is the canonical unit of actionability.  The other
    strategy is useful context, but its optional/observation-only levels must
    not invalidate a complete conditional setup.
    """

    return bool(
        result
        and result.get("status") == "conditional"
        and result.get("data_quality") == "complete"
        and not result.get("missing")
    )


def _group_ids_and_blockers(
    db: Session, instrument: Instrument, as_of: date | None
) -> tuple[list[str], list[str], list[dict[str, Any]]]:
    groups = _effective_groups_for_instrument(db, instrument.id, as_of)
    qualified = _qualified_groups_for_instrument(db, instrument, as_of)
    group_ids = [group.id for group, _score, _membership in groups]
    if not groups:
        return [], ["theme_membership"], []
    if not qualified:
        return group_ids, ["qualified_theme"], []
    evidence = [
        {
            "theme_id": group.id,
            "trading_date": score.trading_date.isoformat(),
            "benchmark": (score.details_json or {}).get("benchmark"),
            "data_quality": score.data_quality,
            "eligible_members": score.eligible_members,
            "relative_return_20d": score.relative_return_20d,
        }
        for group, score, _membership in qualified
    ]
    return [group.id for group, _score, _membership in qualified], [], evidence


def _quality_blockers(
    db: Session, instrument: Instrument, as_of: date | None
) -> list[str]:
    if not as_of:
        return ["data_as_of"]
    context = db.info.get("_decision_contexts", {}).get(as_of.isoformat())
    if context and instrument.id in context["instrument_ids"]:
        quality = context["quality_by_key"].get(
            f"{instrument.exchange}:{instrument.symbol}"
        )
    else:
        quality = db.scalar(
            select(DataQuality)
            .where(
                DataQuality.entity_type == "instrument",
                DataQuality.entity_key == f"{instrument.exchange}:{instrument.symbol}",
                DataQuality.as_of_date <= as_of,
            )
            .order_by(desc(DataQuality.as_of_date), desc(DataQuality.id))
            .limit(1)
        )
    if quality and quality.status in {
        "missing",
        "partial",
        "insufficient",
        "data_incomplete",
    }:
        return list(quality.missing_fields_json or [])
    return []


def _priority_missing(fields: Iterable[str], *, held: bool) -> list[dict[str, str]]:
    priority_by_field = {
        "data_as_of": "market_base",
        "market_bar": "market_base",
        "bars_20d": "market_base",
        "bars_60d": "market_base",
        "benchmark": "theme_discovery",
        "theme_membership": "theme_discovery",
        "qualified_theme": "theme_discovery",
        "institutional_flow_5d": "hot_candidate",
        "foreign_buy": "hot_candidate",
        "trust_buy": "hot_candidate",
        "dealer_buy": "hot_candidate",
        "margin_balance": "hot_candidate",
        "margin_change": "hot_candidate",
        "risk_reward": "action_validation",
        "invalid_price": "action_validation",
        "target_1": "action_validation",
        "signal_data_quality": "action_validation",
        "signal": "action_validation",
    }
    labels = {
        "market_base": "市場基礎層",
        "theme_discovery": "族群發現",
        "hot_candidate": "熱門候選",
        "action_validation": "行動驗證",
    }
    result = []
    for field in dict.fromkeys(str(item) for item in fields if item):
        priority = priority_by_field.get(field, "action_validation")
        if held and priority == "action_validation":
            priority = "持倉風險"
        result.append(
            {
                "field": field,
                "priority": priority,
                "priority_label": labels.get(priority, priority),
                "reason": "尚未取得足以支持此用途的完整資料",
            }
        )
    return result


def build_decision_summary(
    db: Session, instrument: Instrument, as_of: date | None = None
) -> dict[str, Any]:
    run, official_as_of = latest_official_as_of(db)
    if as_of is None:
        as_of = official_as_of
    _prepare_decision_context(db, as_of, [instrument.id])
    context = db.info.get("_decision_contexts", {}).get(
        as_of.isoformat() if as_of else "none"
    )
    if context and instrument.id in context["instrument_ids"]:
        held_position = context["positions_by_instrument"].get(instrument.id)
    else:
        held_position = db.scalar(
            select(PortfolioPosition).where(
                PortfolioPosition.instrument_id == instrument.id
            )
        )
    held = (
        position_held(held_position.shares, held_position.shares_integer)
        if held_position
        else False
    )
    quantity_status = (
        "absent" if held_position is None else "unknown" if held is None else "known"
    )
    unknown_quantity = quantity_status == "unknown"
    position_stop, position_stop_status = read_portfolio_value(
        held_position.stop_price if held_position else None
    )
    invalid_held_stop = held and position_stop_status == "invalid"
    watchlisted = bool(instrument.is_watchlisted)
    bar = _latest_bar(db, instrument.id, as_of)
    quote_read = market_read_status(bar)
    bars = _bars(db, instrument.id, as_of)
    coverage = _instrument_coverage(db, instrument, as_of, bars)
    signals = _latest_strategy_signals(db, instrument.id, as_of)
    generated_at = utc_now_iso()
    decision_context = db.info.get("_decision_contexts", {}).get(
        as_of.isoformat() if as_of else "none"
    )
    strategy_versions = (
        decision_context.get("strategy_versions_by_instrument", {}).get(
            instrument.id, {}
        )
        if decision_context and instrument.id in decision_context["instrument_ids"]
        else {
            name: db.get(StrategyVersion, signal.strategy_version_id)
            if signal.strategy_version_id
            else None
            for name, signal in signals.items()
        }
    )
    strategy_results = {
        name: _strategy_result(
            signals.get(name),
            name,
            as_of,
            strategy_version=strategy_versions.get(name),
            response_generated_at=generated_at,
        )
        for name in REGISTRY
    }
    strategy_results = {
        name: result for name, result in strategy_results.items() if result is not None
    }
    valid_results = [
        result
        for result in strategy_results.values()
        if _strategy_has_valid_levels(result)
    ]
    conditional = [
        result for result in valid_results if result["status"] == "conditional"
    ]
    observation = [
        result for result in valid_results if result["status"] == "observation"
    ]
    complete_observations = [
        result
        for result in strategy_results.values()
        if result.get("status") == "observation"
        and result.get("data_quality") == "complete"
        and not result.get("missing")
    ]
    actionable_conditionals = [
        result for result in conditional if _strategy_is_actionable(result)
    ]
    missing: list[str] = []
    if run is None or run.status != "success" or not official_as_of:
        missing.append("data_as_of")
    if bar is None:
        missing.append("market_bar")
    elif quote_read["status"] == "invalid":
        missing.append("market_bar_read_invalid")
    if coverage["coverage_status"] == "unknown":
        missing.append("taiex_session_baseline")
        # Keep the product-level blocker explicit even though the numeric
        # coverage fields remain null (unknown is not zero measured sessions).
        missing.extend(["bars_20d", "bars_60d"])
    if (
        coverage["missing_bars_to_20"] is not None
        and coverage["missing_bars_to_20"] > 0
    ):
        missing.append("bars_20d")
    if (
        coverage["missing_bars_to_60"] is not None
        and coverage["missing_bars_to_60"] > 0
    ):
        missing.append("bars_60d")
    if not strategy_results and bar is not None and len(bars) < 20:
        missing.append("signal")
    chip_complete, chip_missing, chip_rows = _chips_complete(db, instrument.id, as_of)
    if any(
        isinstance(result.get("evidence"), dict)
        and isinstance(result["evidence"].get("inputs"), dict)
        and result["evidence"]["inputs"].get("margin_eligibility")
        == MARGIN_NOT_APPLICABLE
        for result in strategy_results.values()
    ):
        # Not a margin-financing security on the signal day: its chip rows
        # have no margin values to miss (#392).
        chip_missing = [
            item
            for item in chip_missing
            if item not in {"margin_balance", "margin_change"}
        ]
        chip_complete = not chip_missing
    # A persisted complete conditional signal already records the validated
    # canonical inputs used to create it.  Do not re-apply a broad instrument
    # chip gate to that result here; doing so made a valid action disappear
    # when the alternate strategy or a non-actionable background snapshot was
    # incomplete.  When no actionable conditional exists, keep the
    # fail-closed chip check for a possible observation/wait decision.
    if (
        strategy_results
        and not actionable_conditionals
        and not complete_observations
        and not chip_complete
    ):
        missing.extend(chip_missing)
    group_ids, group_missing, group_evidence = _group_ids_and_blockers(
        db, instrument, as_of
    )
    # A qualified theme is discovery context, not an additional hard gate for
    # a canonical individual strategy.  The strategy's persisted
    # group-relative input remains visible in its evidence and is validated by
    # _strategy_result/pipeline before reaching this layer.
    if not actionable_conditionals and not complete_observations:
        # If there is no complete rule result that can explain the current
        # state, preserve every real strategy/data blocker and fail closed.
        # Complete observation is intentionally excluded: missing trigger or
        # target levels are expected when its rule simply did not pass.
        for result in strategy_results.values():
            missing.extend(result.get("missing", []))
        missing.extend(_quality_blockers(db, instrument, as_of))
    missing = list(dict.fromkeys(missing))
    complete = not missing and bool(strategy_results)
    # A fully scanned instrument may legitimately have no passing setup.  In
    # that case the action is ``no_condition`` but the source data can still be
    # complete; absence of a Signal row is not itself a recommendation.
    data_quality = (
        "complete"
        if not missing and run is not None and run.status == "success" and bar
        else ("missing" if not bar and not official_as_of else "partial")
    )

    current_price = bar.close if bar and bar.core_valid else None
    price_as_of = bar.trading_date.isoformat() if bar and bar.core_valid else None
    previous_close, price_change, price_change_pct, price_change_status = (
        _verified_adjacent_change(db, instrument, bar, bars, as_of)
    )
    levels: dict[str, Any] = {
        "trigger_kind": None,
        "trigger_price": None,
        "entry_low": None,
        "entry_high": None,
        "invalid_price": None,
        "stop_price": None,
        "target_1": None,
        "target_2": None,
        "risk_reward": None,
        "earliest_execution_date": None,
    }
    conflicts: list[str] = []
    if len(conditional) >= 2:
        first, second = conditional[0], conditional[1]
        first_price = first["levels"].get("trigger_price")
        second_price = second["levels"].get("trigger_price")
        if (
            first_price
            and second_price
            and abs(first_price - second_price) / max(first_price, second_price) > 0.05
        ):
            conflicts.append("兩個策略的觸發價差異超過 5%")
    if conditional and observation:
        breakout = next(
            (
                item
                for item in valid_results
                if REGISTRY[item["strategy"]].entry_type == "breakout"
            ),
            None,
        )
        pullback = next(
            (
                item
                for item in valid_results
                if REGISTRY[item["strategy"]].entry_type == "pullback"
            ),
            None,
        )
        if (
            breakout
            and pullback
            and pullback["levels"].get("entry_low")
            and breakout["levels"].get("trigger_price")
        ):
            if breakout["levels"]["trigger_price"] < pullback["levels"]["entry_low"]:
                conflicts.append("突破觸發價低於回踩區")

    # A conditional setup is taken in REGISTRY order; a wait prefers the
    # pullback entry type.
    selected: dict[str, Any] | None = None
    if conditional:
        selected = conditional[0]
    elif observation:
        selected = next(
            (
                item
                for item in observation
                if REGISTRY[item["strategy"]].entry_type == "pullback"
            ),
            observation[0],
        )
    if complete and selected:
        selected_levels = selected["levels"]
        levels.update(
            {
                "trigger_kind": REGISTRY[selected["strategy"]].entry_type,
                "trigger_price": selected_levels.get("trigger_price"),
                "entry_low": selected_levels.get("entry_low"),
                "entry_high": selected_levels.get("entry_high"),
                "invalid_price": selected_levels.get("invalid_price"),
                "stop_price": position_stop
                if position_stop_status != "missing"
                else selected_levels.get("invalid_price"),
                "target_1": selected_levels.get("target_1"),
                "target_2": selected_levels.get("target_2"),
                "risk_reward": selected.get("risk_reward"),
                "earliest_execution_date": selected.get("earliest_execution_date"),
            }
        )

    context = db.info.get("_decision_contexts", {}).get(
        as_of.isoformat() if as_of else "none"
    )
    if context and instrument.id in context["instrument_ids"]:
        related_events = context["events_by_instrument"].get(instrument.id, [])[:5]
    else:
        related_events = db.scalars(
            select(Event)
            .where(
                Event.instrument_id == instrument.id,
                Event.event_date <= (as_of or date.max),
            )
            .order_by(desc(Event.event_date), desc(Event.id))
            .limit(5)
        ).all()
    recent_event_cutoff = (as_of - timedelta(days=7)) if as_of else date.min
    has_recent_event = any(
        event.event_date >= recent_event_cutoff
        and (event.source or "")
        .casefold()
        .startswith(("mops", "twse", "tpex", "official"))
        for event in related_events
    )
    product_time = build_action_product_time(
        as_of=as_of,
        price_as_of=price_as_of,
        earliest_execution_date=levels.get("earliest_execution_date"),
        related_events=related_events,
        collected_at=run.finished_at if run else None,
        response_generated_at=generated_at,
        legacy_generated_at=generated_at,
    )

    if not complete:
        action_state = "data_insufficient" if missing else "no_condition"
    elif unknown_quantity:
        action_state = "manual_review"
    elif invalid_held_stop:
        action_state = "manual_review"
    elif (
        held
        and current_price is not None
        and levels.get("stop_price") is not None
        and current_price <= levels["stop_price"]
    ):
        action_state = "reduce_exit"
    elif held:
        action_state = "hold_observe"
    elif conflicts:
        action_state = "manual_review"
    elif conditional:
        action_state = "conditional_entry"
    elif observation:
        action_state = (
            "wait_pullback"
            if selected and REGISTRY[selected["strategy"]].entry_type == "pullback"
            else "wait_breakout"
        )
    else:
        action_state = "no_condition"

    if action_state == "reduce_exit":
        priority = 0
    elif action_state == "data_insufficient":
        priority = (
            1
            if held or unknown_quantity
            else (4 if watchlisted or has_recent_event else 6)
        )
    elif action_state == "conditional_entry":
        priority = 2
    elif action_state in {"wait_breakout", "wait_pullback", "manual_review"}:
        priority = 3
    elif action_state == "hold_observe":
        priority = 4
    else:
        priority = 5

    gap_reasons: list[dict[str, str]] = []
    if action_state == "data_insufficient":
        action_instruction = "現在：先不行動"
        coverage_gaps: list[str] = []
        if coverage["coverage_status"] == "unknown":
            data_gap = "尚無可核實交易日基準，尚不能計算進場、失效與目標價。"
        else:
            if (
                coverage["missing_bars_to_20"] is not None
                and coverage["missing_bars_to_20"] > 0
            ):
                coverage_gaps.append(
                    f"20 日基準還缺 {coverage['missing_bars_to_20']} 個有效交易日"
                )
            if (
                coverage["missing_bars_to_60"] is not None
                and coverage["missing_bars_to_60"] > 0
            ):
                coverage_gaps.append(
                    f"60 日基準還缺 {coverage['missing_bars_to_60']} 個有效交易日"
                )
            if coverage_gaps:
                data_gap = "；".join(coverage_gaps) + "，尚不能計算進場、失效與目標價。"
            elif any(
                field in missing
                for field in (
                    "institutional_flow_5d",
                    "foreign_buy",
                    "trust_buy",
                    "dealer_buy",
                    "margin_balance",
                    "margin_change",
                )
            ):
                data_gap = "官方籌碼資料尚未完整，尚不能驗證進場、失效與目標價。"
            elif any(
                field in missing for field in ("theme_membership", "qualified_theme")
            ):
                data_gap = "官方族群資料尚未完整，尚不能驗證進場、失效與目標價。"
            else:
                data_gap = "研究資料尚未完整，尚不能計算進場、失效與目標價。"
        stock_sessions = [
            day
            for day in db.info.get("_decision_taiex_dates", {}).get(
                as_of.isoformat() if as_of else "none", []
            )
            if instrument.listing_date is None or day >= instrument.listing_date
        ]
        gap_reasons = data_gap_reasons(
            coverage=coverage,
            missing=missing,
            chip_rows=_recent_chip_rows(db, instrument.id, as_of),
            sessions=sorted(set(stock_sessions)),
            strategy_results=strategy_results,
            group_missing=group_missing,
            chip_collected=lambda day, group: _exchange_has_chips(
                db, instrument.exchange, day, group
            ),
        )
    elif action_state == "conditional_entry":
        action_instruction = "現在：條件成立；僅在觸發價與風險條件同時符合時行動。"
        data_gap = None
    elif action_state == "wait_breakout":
        action_instruction = "現在：等待突破觸發。"
        data_gap = None
    elif action_state == "wait_pullback":
        action_instruction = "現在：等待回踩區與重新轉強。"
        data_gap = None
    elif action_state == "reduce_exit":
        action_instruction = "現在：檢查減碼／退場條件。"
        data_gap = None
    elif action_state == "hold_observe":
        action_instruction = "現在：持有觀察，等待條件或風險變化。"
        data_gap = None
    elif action_state == "manual_review":
        action_instruction = (
            "庫存股數待核實，先核對原記錄。"
            if unknown_quantity
            else "庫存停損待核實，先核對原記錄。"
            if invalid_held_stop
            else "現在：先人工核對互相衝突的條件。"
        )
        data_gap = None
    else:
        action_instruction = "現在：先觀察，尚無成立條件。"
        data_gap = None

    reasons: list[str] = []
    if action_state == "data_insufficient":
        reasons.append("策略判斷資料尚未齊備，暫時不能形成可執行條件")
    if held and action_state == "reduce_exit":
        reasons.append("持倉現價已觸及持倉停損／策略失效界線")
    if action_state == "manual_review" and invalid_held_stop:
        reasons.append("庫存停損待核實，先核對原記錄。")
    if action_state == "manual_review" and unknown_quantity:
        reasons.append("庫存股數待核實，先核對原記錄。")
    if selected and selected.get("rationale"):
        reasons.append(str(selected["rationale"]))
    if group_evidence:
        reasons.append("至少一個有效族群具備 TAIEX 相對強弱與成員門檻")
    if conflicts:
        reasons.append("兩個策略條件存在衝突，保留兩者供人工判讀")
    if not strategy_results and action_state == "no_condition":
        reasons.append("截至目前沒有 canonical 策略條件成立")
    reasons = reasons[:3]

    display_reasons = [display_reason(reason) for reason in reasons]
    selected_strategy = selected.get("strategy") if selected else None
    if action_state == "data_insufficient":
        display_instruction = "目前無法產生研究動作。"
        if data_gap:
            display_instruction += " " + data_gap
    elif action_state == "conditional_entry":
        display_instruction = "僅在觸發價與資料條件同時成立時研究進場；最早下一個可判定交易日（T+1）再檢查。"
    elif action_state == "wait_breakout":
        display_instruction = "等待收盤符合突破觀察門檻後，再重新核對量能、族群與籌碼。"
    elif action_state == "wait_pullback":
        display_instruction = "等待回到觀察區間後，再重新核對趨勢、量能與籌碼。"
    elif action_state == "hold_observe":
        display_instruction = (
            "目前未見已核實的減碼／退場條件；持續留意規則停損、使用者停損與資料更新。"
        )
    elif action_state == "reduce_exit":
        display_instruction = (
            "已碰到既定風險條件，請依自己的風險規畫重新研究減碼或退場。"
        )
    elif action_state == "manual_review":
        display_instruction = (
            "庫存股數待核實，先核對原記錄。"
            if unknown_quantity
            else "庫存停損待核實，先核對原記錄。"
            if invalid_held_stop
            else "資料截止、價位或研究條件存在無法自動調和的衝突，先人工核對證據。"
        )
    else:
        display_instruction = "資料足夠，但目前尚未符合研究條件；持續觀察。"

    action_field_mapping = {
        "trigger_price": (
            REGISTRY[selected["strategy"]].level_fields["trigger_price"]
            if selected and selected.get("strategy") in REGISTRY
            else "trigger_price"
        ),
        "entry_low": "pullback_low",
        "entry_high": "pullback_high",
        "invalid_price": "invalid_price",
        "target_1": "target_1",
        "target_2": "target_2",
    }
    selected_level_semantics = (
        selected.get("level_semantics")
        if selected
        and action_state != "manual_review"
        and isinstance(selected.get("level_semantics"), dict)
        else None
    )
    if selected_level_semantics is None:
        selected_level_semantics = build_level_semantics(
            strategy_name=selected.get("level_semantics", {})
            .get("strategy", {})
            .get("name")
            if selected and action_state != "manual_review"
            else None,
            strategy_version=selected.get("level_semantics", {})
            .get("strategy", {})
            .get("version")
            if selected and action_state != "manual_review"
            else None,
            field_mapping=action_field_mapping,
            response_generated_at=generated_at,
        )
    stop_price_semantics = build_stop_price_semantics(
        has_position_stop=position_stop_status == "known",
        has_rule_fallback=bool(
            position_stop_status == "missing" and levels.get("stop_price") is not None
        ),
        rule_semantics_known=selected_level_semantics.get("kind") == "rule_reference",
        invalid_position_stop=position_stop_status == "invalid",
    )

    primary_levels: dict[str, Any] = {}
    if action_state == "conditional_entry":
        primary_levels = {
            "kind": "trigger_invalid",
            "trigger": levels.get("trigger_price"),
            "invalid": levels.get("invalid_price"),
        }
    elif action_state == "wait_breakout":
        primary_levels = {
            "kind": "breakout_observation",
            "trigger": levels.get("trigger_price"),
        }
    elif action_state == "wait_pullback":
        primary_levels = {
            "kind": "pullback_observation",
            "low": levels.get("entry_low"),
            "high": levels.get("entry_high"),
        }
    elif action_state in {"hold_observe", "reduce_exit"}:
        primary_levels = {"kind": "risk", "stop": levels.get("stop_price")}
    if primary_levels:
        semantic_fields = selected_level_semantics.get("fields", {})
        primary_levels["semantics"] = {
            "trigger": semantic_fields.get("trigger_price"),
            "invalid": semantic_fields.get("invalid_price"),
            "low": semantic_fields.get("entry_low"),
            "high": semantic_fields.get("entry_high"),
            "stop": stop_price_semantics if "stop" in primary_levels else None,
        }

    context_badges: list[str] = []
    if held:
        context_badges.append("持倉")
    elif unknown_quantity:
        context_badges.append("股數待核實")
    if watchlisted:
        context_badges.append("自選")
    if has_recent_event:
        context_badges.append("已核實個股公告")
    if group_evidence:
        context_badges.append("族群觀察")

    evidence_refs = []
    if run:
        evidence_refs.append(f"ingestion_run:{run.id}")
    if bar:
        evidence_refs.append(f"market_bar:{bar.id}")
        if bar.raw_payload_id:
            evidence_refs.append(f"raw_payload:{bar.raw_payload_id}")
    for row in chip_rows:
        if row.raw_payload_id:
            evidence_refs.append(f"raw_payload:{row.raw_payload_id}")
    for result in strategy_results.values():
        evidence_refs.append(f"signal:{result['signal_id']}")
    evidence_refs.extend(f"theme:{group_id}" for group_id in group_ids)
    evidence_refs = list(dict.fromkeys(evidence_refs))
    return {
        "instrument": {
            "id": instrument.id,
            "exchange": instrument.exchange,
            "symbol": instrument.symbol,
            "name": instrument.name,
            "instrument_type": instrument.instrument_type,
            "etf_category": instrument.etf_category,
        },
        "as_of": as_of.isoformat() if as_of else None,
        "generated_at": generated_at,
        "product_time": product_time,
        "response_generated_at": product_time["response_generated_at"],
        "level_semantics": selected_level_semantics,
        "action_state": action_state,
        "action_label_zh": ACTION_LABELS[action_state],
        "action_instruction": action_instruction,
        "display_action": display_action_label(action_state),
        "display_instruction": display_instruction,
        "display_reasons": display_reasons,
        # A data gap's main reason is its first cause (#511); a machine field
        # name such as bars_60d has no sentence of its own.
        "primary_reason": {"label": gap_reasons[0]["label"], "scope": "research"}
        if gap_reasons
        else primary_reason(
            action_state=action_state,
            reasons=reasons,
            missing=missing,
            strategy=selected_strategy,
            unmet=_fewest_unmet(strategy_results)
            if action_state == "no_condition"
            else None,
        ),
        "primary_levels": primary_levels,
        "data_status": {
            "source": "official_snapshot"
            if bar
            and bar.core_valid
            and not str(bar.source or "").lower().startswith("fixture")
            else "snapshot_pending",
            "market": "complete"
            if quote_read["status"] == "known"
            else "partial"
            if bar
            else "missing",
            "strategy": "complete" if data_quality == "complete" else "partial",
        },
        "context_badges": context_badges[:3],
        "detail_url": f"/stocks/{instrument.exchange}/{instrument.symbol}",
        "data_gap": data_gap,
        "gap_reasons": gap_reasons,
        "priority": priority,
        "held": held,
        "position_quantity_status": quantity_status,
        "watchlisted": watchlisted,
        "current_price": current_price if bar else None,
        "market_read": quote_read,
        "price_as_of": price_as_of,
        "previous_close": previous_close,
        "price_change": price_change,
        "price_change_pct": price_change_pct,
        "price_change_status": price_change_status,
        **levels,
        "primary_strategy": selected.get("strategy") if selected else None,
        "alternative_strategies": [
            result["strategy"]
            for result in strategy_results.values()
            if not selected or result["strategy"] != selected["strategy"]
        ],
        "strategies": list(strategy_results.values()),
        "reasons": reasons,
        "conflicts": conflicts,
        "evidence_refs": evidence_refs,
        "data_quality": data_quality,
        "blocking_reasons": missing,
        "missing_data_priority": _priority_missing(missing, held=held is True),
        "theme_ids": group_ids,
        "event_ids": [event.id for event in related_events],
        "data_cutoff": as_of.isoformat() if as_of else None,
        "coverage": coverage,
        "stop_price_semantics": stop_price_semantics,
    }


def _latest_group_scores(
    db: Session, as_of: date | None
) -> list[tuple[ThemeGroup, GroupDailyScore]]:
    if not as_of:
        return []
    # Only each group's latest day is loaded: the scores carry large JSON.
    latest = (
        select(
            GroupDailyScore.group_id,
            func.max(GroupDailyScore.trading_date).label("day"),
        )
        .where(GroupDailyScore.trading_date <= as_of)
        .group_by(GroupDailyScore.group_id)
        .subquery()
    )
    rows = db.execute(
        select(ThemeGroup, GroupDailyScore)
        .join(GroupDailyScore, GroupDailyScore.group_id == ThemeGroup.id)
        .join(
            latest,
            and_(
                latest.c.group_id == GroupDailyScore.group_id,
                latest.c.day == GroupDailyScore.trading_date,
            ),
        )
        .where(ThemeGroup.active.is_(True))
        .order_by(desc(GroupDailyScore.id))
    ).all()
    result: list[tuple[ThemeGroup, GroupDailyScore]] = []
    seen: set[str] = set()
    for group, score in rows:
        if group.id not in seen:
            seen.add(group.id)
            result.append((group, score))
    return result


def _group_candidate_ids(
    db: Session,
    group: ThemeGroup,
    score: GroupDailyScore,
    as_of: date,
) -> set[int]:
    """Resolve score-day identities, then retain the same current members.

    Instrument status/type/category are current metadata, not historical
    truth. A score without the identity marker has symbol text only and
    contributes no candidates.
    """
    details = score.details_json
    if not isinstance(details, dict):
        return set()
    symbols = details.get("candidate_symbols")
    if (
        not isinstance(symbols, list)
        or len(symbols) > MAX_GROUP_CANDIDATES
        or any(type(symbol) is not str or not symbol.strip() for symbol in symbols)
    ):
        return set()
    if details.get("candidate_identity_version") != "instrument-id-v1":
        return set()
    candidates = details.get("candidate_instruments")
    if not isinstance(candidates, list) or len(candidates) > MAX_GROUP_CANDIDATES:
        return set()
    ids, pairs = set(), set()
    for candidate in candidates:
        if not isinstance(candidate, dict):
            return set()
        item_id = candidate.get("instrument_id")
        exchange, symbol = candidate.get("exchange"), candidate.get("symbol")
        if (
            type(item_id) is not int
            or item_id <= 0
            or type(exchange) is not str
            or not exchange.strip()
            or type(symbol) is not str
            or not symbol.strip()
        ):
            return set()
        if item_id in ids or (exchange, symbol) in pairs:
            return set()
        ids.add(item_id)
        pairs.add((exchange, symbol))
    if [candidate["symbol"] for candidate in candidates] != symbols:
        return set()
    if not symbols:
        return set()

    # Small projections only: this runs before action-center pagination.
    rows = db.execute(
        select(
            Instrument.id,
            Instrument.exchange,
            Instrument.symbol,
            Instrument.status,
            Instrument.instrument_type,
            Instrument.etf_category,
            GroupMembership.valid_from,
            GroupMembership.valid_to,
        )
        .join(GroupMembership, GroupMembership.instrument_id == Instrument.id)
        .where(
            GroupMembership.group_id == group.id,
            GroupMembership.valid_from <= as_of,
            (
                GroupMembership.valid_to.is_(None)
                | (GroupMembership.valid_to >= score.trading_date)
            ),
        )
    ).all()
    is_etf_group = (
        group.group_type in {"etf", "instrument_theme"} or "etf" in group.name.lower()
    )
    source_members, current_ids = {}, set()
    for item_id, exchange, symbol, status, kind, category, start, end in rows:
        allowed = (
            (kind == "etf" and category in ETF_CATEGORIES)
            if is_etf_group
            else kind in {"stock", "ipo"}
        )
        if not allowed:
            continue
        if start <= score.trading_date and (end is None or end >= score.trading_date):
            source_members[item_id] = (exchange, symbol)
        if start <= as_of and (end is None or end >= as_of) and status == "active":
            current_ids.add(item_id)
    for candidate in candidates:
        if source_members.get(candidate["instrument_id"]) != (
            candidate["exchange"],
            candidate["symbol"],
        ):
            return set()
    return {candidate["instrument_id"] for candidate in candidates} & current_ids


def position_holding_ids(
    db: Session, instrument_ids: Iterable[int] | None = None
) -> tuple[set[int], set[int], set[int]]:
    """Read cheap quantity projections; record existence never proves holding."""
    query = (
        select(
            PortfolioPosition.instrument_id,
            PortfolioPosition.shares,
            PortfolioPosition.shares_integer,
        )
        .join(Instrument, Instrument.id == PortfolioPosition.instrument_id)
        .where(Instrument.status == "active")
    )
    if instrument_ids is not None:
        query = query.where(PortfolioPosition.instrument_id.in_(list(instrument_ids)))
    held_ids, unknown_ids, recorded_ids = set(), set(), set()
    for instrument_id, legacy, integer in db.execute(query):
        recorded_ids.add(instrument_id)
        held = position_held(legacy, integer)
        if held is True:
            held_ids.add(instrument_id)
        elif held is None:
            unknown_ids.add(instrument_id)
    return held_ids, unknown_ids, recorded_ids


@dataclass(frozen=True)
class ActionTier:
    tier: int
    key: str
    label: str
    # In-tier sort fields, in order (ACTION_TIER_SORT_FIELDS); a None value sorts last.
    order: tuple[str, ...]


# action_tier_v1 (#277-A, UI_COPY_SPEC §5): the action list is a cheap projection
# sorted by tier, then by each tier's own fields.  It orders the list only; the
# action summary of each row is built afterwards and is not changed (PRODUCT_SPEC
# §6).  Pinned by tests: a rule or order change is a new version.
ACTION_TIER_VERSION = "action_tier_v1"
ACTION_TIERS: tuple[ActionTier, ...] = (
    ActionTier(0, "holding_risk", "持倉風險", ("holding_state", "symbol", "exchange")),
    ActionTier(1, "candidate", "今日候選", ("candidate_rank", "symbol", "exchange")),
    ActionTier(2, "conditional", "其他成立條件", ("group_rank", "symbol", "exchange")),
    ActionTier(
        3, "near", "接近成立", ("unmet_conditions", "price_gap", "symbol", "exchange")
    ),
    ActionTier(
        4, "observation", "其他觀察", ("unmet_conditions", "symbol", "exchange")
    ),
    ActionTier(
        5, "data_insufficient", "資料不足", ("watchlist_first", "symbol", "exchange")
    ),
)
# Tier 0 by the holding's action summary; any other state follows these.
HOLDING_STATE_ORDER = (
    "reduce_exit",
    "manual_review",
    "data_insufficient",
    "hold_observe",
)
# The tiers each list view shows; holdings (tier 0) and the watchlist show in every view.
ACTION_VIEWS: dict[str, tuple[int, ...]] = {
    "focus": (0, 1, 2, 3),
    "with_observation": (0, 1, 2, 3, 4),
    "all": (0, 1, 2, 3, 4, 5),
}
DEFAULT_ACTION_VIEW = "focus"
# Tiers 2 and 4 need a bar row on each of the last 60 verified sessions (the
# summary's 60-day readiness, _instrument_coverage); without them the row is
# tier 5, as its summary is data_insufficient.
ACTION_TIER_BAR_SESSIONS = 60
# Tier 3 接近成立 (#277-B): an observation whose strategy_levels row has levels
# the next session can reach, whose only unmet conditions are of these kinds,
# and whose price gap (next session basis) is at most the entry type's bound.
ACTION_NEAR_UNMET_KINDS = ("price", "volume")
ACTION_NEAR_PRICE_GAP = {"breakout": 0.03, "pullback": 0.02}
# Met conditions of these kinds are not named on a card (「…已達成」).
ACTION_NEAR_SILENT_KINDS = ("eligibility", "data", *ACTION_NEAR_UNMET_KINDS)


@dataclass
class ActionTierRow:
    """One instrument of the action-center projection (no decision summary)."""

    instrument_id: int
    exchange: str
    symbol: str
    name: str
    is_etf: bool
    watchlisted: bool
    tier: int
    candidate_rank: int | None = None
    candidate_score: float | None = None
    group_rank: int | None = None
    unmet_conditions: int | None = None
    price_gap: float | None = None
    holding_state: str | None = None
    # Tiers 3 and 4: the strategy_nearness of the nearest strategy; None
    # without a strategy_levels row.
    nearness: dict[str, Any] | None = None


def _holding_state_index(row: ActionTierRow) -> int:
    if row.holding_state in HOLDING_STATE_ORDER:
        return HOLDING_STATE_ORDER.index(row.holding_state)
    return len(HOLDING_STATE_ORDER)


ACTION_TIER_SORT_FIELDS: dict[str, Callable[[ActionTierRow], Any]] = {
    "holding_state": _holding_state_index,
    "candidate_rank": lambda row: row.candidate_rank,
    "group_rank": lambda row: row.group_rank,
    "unmet_conditions": lambda row: row.unmet_conditions,
    "price_gap": lambda row: row.price_gap,
    "watchlist_first": lambda row: not row.watchlisted,
    "symbol": lambda row: row.symbol,
    "exchange": lambda row: row.exchange,
}


def action_tier_sort_key(row: ActionTierRow) -> tuple[Any, ...]:
    key: list[Any] = [row.tier]
    for field in ACTION_TIERS[row.tier].order:
        value = ACTION_TIER_SORT_FIELDS[field](row)
        key.extend((value is None, value if value is not None else 0))
    return (*key, row.instrument_id)


def _best_group_ranks(db: Session, ids: set[int], as_of: date) -> dict[int, int]:
    """Each instrument's best rank among its active groups' scores of ``as_of``."""

    if not ids:
        return {}
    ranks: dict[int, int] = {}
    for instrument_id, rank in db.execute(
        select(GroupMembership.instrument_id, GroupDailyScore.rank)
        .join(GroupDailyScore, GroupDailyScore.group_id == GroupMembership.group_id)
        .join(ThemeGroup, ThemeGroup.id == GroupMembership.group_id)
        .where(
            ThemeGroup.active.is_(True),
            GroupMembership.instrument_id.in_(list(ids)),
            GroupMembership.valid_from <= as_of,
            GroupMembership.valid_to.is_(None) | (GroupMembership.valid_to >= as_of),
            GroupDailyScore.trading_date == as_of,
            GroupDailyScore.rank.is_not(None),
        )
    ).all():
        ranks[instrument_id] = min(rank, ranks.get(instrument_id, rank))
    return ranks


def _price_gap(condition: dict[str, Any] | None) -> float | None:
    """The price condition's distance to the next session's close (0 when met on T)."""

    if condition is None:
        return None
    if condition.get("satisfied") is True:
        return 0.0
    next_session = condition.get("next_session")
    gap = next_session.get("gap") if isinstance(next_session, dict) else None
    if isinstance(gap, bool) or not isinstance(gap, (int, float)):
        return None
    if not math.isfinite(gap):
        return None
    return round(abs(gap), 6)


def _nearness_item(strategy: Any, condition: dict[str, Any]) -> dict[str, Any]:
    """One unmet condition of a card: its short name and a gap or a ratio, no price."""

    kind = condition.get("kind")
    next_session = condition.get("next_session")
    volume = kind == "volume"
    return {
        "code": condition.get("code"),
        "kind": kind,
        "short_label": strategy.short_label(str(condition.get("code"))),
        "gap": _price_gap(condition) if kind == "price" else None,
        "position": next_session.get("position")
        if kind == "price" and isinstance(next_session, dict)
        else None,
        # Ratios of volume only: a price condition's values are prices (AC-B3).
        "actual": condition.get("actual") if volume else None,
        "threshold": condition.get("threshold") if volume else None,
        "threshold_high": condition.get("threshold_high") if volume else None,
        "operator": condition.get("operator") if volume else None,
    }


def strategy_nearness(
    strategy: Any,
    availability: str | None,
    reachable_next_session: bool | None,
    conditions: list[dict[str, Any]],
) -> dict[str, Any]:
    """How near one observation is to passing, from its strategy_levels row.

    ``near`` is the tier 3 rule of action_tier_v1 (UI_COPY_SPEC §5).  Only
    the condition list and the price gap are read; the row's price levels
    never enter the action list (#277-B AC-B3).
    """

    unmet = [item for item in conditions if item.get("satisfied") is False]
    gap = _price_gap(
        next((item for item in conditions if item.get("kind") == "price"), None)
    )
    bound = ACTION_NEAR_PRICE_GAP.get(strategy.entry_type)
    near = (
        availability == "levels"
        and reachable_next_session is not False
        and bool(unmet)
        and all(item.get("satisfied") is not None for item in conditions)
        and all(item.get("kind") in ACTION_NEAR_UNMET_KINDS for item in unmet)
        and gap is not None
        and bound is not None
        and gap <= bound
    )
    return {
        "strategy": strategy.key,
        "label": strategy.label_zh,
        "near": near,
        "unmet_count": len(unmet),
        "price_gap": gap,
        "unmet": [_nearness_item(strategy, item) for item in unmet],
        "met_short_labels": list(
            dict.fromkeys(
                label
                for item in conditions
                if item.get("satisfied") is True
                and item.get("kind") not in ACTION_NEAR_SILENT_KINDS
                and (label := strategy.short_label(str(item.get("code"))))
            )
        ),
    }


def nearest_strategy(items: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Fewest unmet conditions, then the smaller price gap, then REGISTRY order."""

    if not items:
        return None
    order = list(REGISTRY)
    return min(
        items,
        key=lambda item: (
            item["unmet_count"],
            item["price_gap"] is None,
            item["price_gap"] or 0,
            order.index(item["strategy"]) if item["strategy"] in order else len(order),
        ),
    )


def _observation_nearness(
    db: Session, signals: list[tuple[int, int, tuple[str, str, str]]]
) -> dict[int, list[dict[str, Any]]]:
    """Per instrument, the strategy_nearness of each observation signal with a row.

    Reads ``strategy_levels`` of the current levels version (#273); a signal
    without its row contributes nothing.
    """

    strategies = {
        signal_id: strategy
        for signal_id, _instrument_id, version in signals
        if (strategy := current_strategy(*version)) is not None
    }
    if not strategies:
        return {}
    instrument_of = {
        signal_id: instrument_id for signal_id, instrument_id, _ in signals
    }
    defaults = {
        strategy.key: level_rules.condition_defaults(strategy)
        for strategy in {
            strategy.key: strategy for strategy in strategies.values()
        }.values()
    }
    found: dict[int, list[dict[str, Any]]] = {}
    for signal_id, availability, reachable, stored in db.execute(
        select(
            StrategyLevel.signal_id,
            StrategyLevel.availability,
            StrategyLevel.reachable_next_session,
            StrategyLevel.conditions_json,
        ).where(
            StrategyLevel.signal_id.in_(list(strategies)),
            StrategyLevel.levels_version == STRATEGY_LEVELS_VERSION,
        )
    ).all():
        strategy = strategies[signal_id]
        conditions = level_rules.expand_conditions(
            strategy, stored, defaults=defaults[strategy.key]
        )
        found.setdefault(instrument_of[signal_id], []).append(
            strategy_nearness(strategy, availability, reachable, conditions)
        )
    return found


def _tier_signals(
    db: Session, as_of: date, instrument_ids: Iterable[int] | None = None
) -> tuple[set[int], list[tuple[int, int, tuple[str, str, str]]]]:
    """Instruments with a complete conditional signal on ``as_of``, and the
    complete observation signals (id, instrument id, strategy version)."""

    query = (
        select(
            Signal.id,
            Signal.instrument_id,
            Signal.status,
            StrategyVersion.name,
            StrategyVersion.version,
            StrategyVersion.formula_version,
        )
        .join(StrategyVersion, StrategyVersion.id == Signal.strategy_version_id)
        .join(Instrument, Instrument.id == Signal.instrument_id)
        .where(
            Instrument.status == "active",
            Signal.signal_date == as_of,
            # Keep the concat(""): it hides the status from the planner. Without it SQLite takes ix_signals_status and
            # reads every stored observation of every date (316 MB of a 913 MB table) to keep one day's (#1866).
            Signal.status.concat("").in_(("conditional", "observation")),
            Signal.data_quality == "complete",
            readable_signal(),
        )
    )
    if instrument_ids is not None:
        query = query.where(Signal.instrument_id.in_(list(instrument_ids)))
    conditional_ids: set[int] = set()
    observation_signals: list[tuple[int, int, tuple[str, str, str]]] = []
    # Column projections only: a StrategyVersion row carries config JSON.
    for signal_id, instrument_id, status, name, version, formula in db.execute(
        query
    ).all():
        # A canonical conditional signal is an action candidate even when
        # its instrument is not one of the currently qualified theme's
        # displayed candidates.
        if status == "conditional":
            conditional_ids.add(instrument_id)
        else:
            observation_signals.append(
                (signal_id, instrument_id, (name, version, formula))
            )
    return conditional_ids, observation_signals


def near_instrument_ids(
    db: Session, as_of: date | None, instrument_ids: Iterable[int]
) -> set[int]:
    """Instruments of ``instrument_ids`` the action list puts in tier 3 when
    not held: no conditional signal, 60 sessions of bars, a near strategy.

    The theme member table's 接近成立 badge (#277-B); a candidate is always
    conditional, so it is never here.
    """

    if as_of is None:
        return set()
    ids = list(instrument_ids)
    if not ids:
        return set()
    conditional_ids, observation_signals = _tier_signals(db, as_of, ids)
    observed = {item[1] for item in observation_signals} - conditional_ids
    observed -= _short_of_bars(db, observed, as_of)
    nearness = _observation_nearness(
        db, [item for item in observation_signals if item[1] in observed]
    )
    return {
        instrument_id
        for instrument_id, items in nearness.items()
        if any(item["near"] for item in items)
    }


def _short_of_bars(db: Session, ids: set[int], as_of: date) -> set[int]:
    """Instruments without a bar row on each of the last 60 verified sessions.

    A missing row is a missing valid bar, so the summary of each of these is
    data_insufficient (bars_60d): a cheap sufficient condition of that blocker,
    read with one count instead of building the summaries.
    """

    if not ids:
        return set()
    cache = db.info.setdefault("_decision_taiex_dates", {})
    key = as_of.isoformat()
    if key not in cache:
        cache[key] = verified_taiex_sessions(
            db, end_date=as_of, require_provenance=True, limit=120
        )
    window = list(dict.fromkeys(cache[key]))[-ACTION_TIER_BAR_SESSIONS:]
    if len(window) < ACTION_TIER_BAR_SESSIONS:
        return set(ids)
    covered = dict(
        db.execute(
            select(
                MarketBar.instrument_id, func.count(MarketBar.trading_date.distinct())
            )
            .where(
                MarketBar.instrument_id.in_(list(ids)),
                MarketBar.trading_date.in_(window),
            )
            .group_by(MarketBar.instrument_id)
        ).all()
    )
    listed = dict(
        db.execute(
            select(Instrument.id, Instrument.listing_date).where(
                Instrument.id.in_(list(ids))
            )
        ).all()
    )
    return {
        item_id
        for item_id in ids
        # Listed after the window opened: fewer than 60 eligible sessions.
        if (listed.get(item_id) is not None and listed[item_id] > window[0])
        or covered.get(item_id, 0) < ACTION_TIER_BAR_SESSIONS
    }


@dataclass
class DailyTier:
    """One instrument's action tier from the day's data, before holdings.

    The daily-data half of ``action_tier_rows`` (Issue #476): what signals,
    candidates, group scores, events, bars and strategy_levels of ``as_of``
    give an instrument.  Holdings (tier 0), the watchlist and names are read
    at request time by ``compose_action_tier_rows``, so a position or
    watchlist change never waits for a recomputation.
    """

    tier: int
    candidate_rank: int | None = None
    candidate_score: float | None = None
    group_rank: int | None = None
    unmet_conditions: int | None = None
    price_gap: float | None = None
    nearness: dict[str, Any] | None = None


def daily_action_tiers(db: Session, as_of: date | None) -> dict[int, DailyTier]:
    """The daily-data tier of every instrument the day's data lists.

    ``app.action_tier_store`` stores this per trading day; ``action_tier_rows``
    computes it live.  Tiers 1 to 5 only: a holding's tier 0 is applied on top.
    """

    if not as_of:
        return {}
    conditional_ids, observation_signals = _tier_signals(db, as_of)
    observation_ids = {item[1] for item in observation_signals}
    candidate_rows: dict[int, tuple[int, float]] = {}
    run = read_candidate_run(db, as_of)
    if run is not None:
        for instrument_id, rank, score in db.execute(
            select(
                DailyCandidate.instrument_id,
                DailyCandidate.rank,
                DailyCandidate.total_score,
            ).where(DailyCandidate.candidate_run_id == run.id)
        ).all():
            candidate_rows[instrument_id] = (rank, score)
    group_candidate_ids: set[int] = set()
    for group, score in _latest_group_scores(db, as_of):
        if (
            score.data_quality != "complete"
            or (score.eligible_members or 0) < 3
            or score.rank is None
        ):
            continue
        details = score.details_json
        if not isinstance(details, dict) or details.get("benchmark") != "TAIEX":
            continue
        group_candidate_ids.update(_group_candidate_ids(db, group, score, as_of))
    # Recent official events keep an instrument in the list but never raise
    # its tier (action_tier_v1).
    event_ids = set(
        db.scalars(
            select(Event.instrument_id).where(
                Event.instrument_id.is_not(None),
                Event.event_date >= as_of - timedelta(days=7),
                Event.event_date <= as_of,
            )
        ).all()
    )
    daily_ids = (
        conditional_ids
        | observation_ids
        | set(candidate_rows)
        | group_candidate_ids
        | event_ids
    )
    if not daily_ids:
        return {}
    # Tiers 2 and 4 need the summary's 60-day bars; without them the row is
    # tier 5.  A holding is tier 0 whatever its bars, so holdings are not
    # excluded here: the result of every other row is the same.
    short = _short_of_bars(
        db, (conditional_ids | observation_ids) - set(candidate_rows), as_of
    )
    conditional_ids -= short
    observation_ids -= short
    group_ranks = _best_group_ranks(db, conditional_ids - set(candidate_rows), as_of)
    nearness = _observation_nearness(
        db,
        [
            item
            for item in observation_signals
            if item[1] not in conditional_ids and item[1] not in candidate_rows
        ],
    )
    tiers: dict[int, DailyTier] = {}
    for item_id in daily_ids:
        if item_id in candidate_rows:
            rank, score = candidate_rows[item_id]
            tiers[item_id] = DailyTier(1, candidate_rank=rank, candidate_score=score)
        elif item_id in conditional_ids:
            tiers[item_id] = DailyTier(2, group_rank=group_ranks.get(item_id))
        elif item_id in observation_ids:
            items = nearness.get(item_id, [])
            near = nearest_strategy([item for item in items if item["near"]])
            chosen = near or nearest_strategy(items)
            tiers[item_id] = DailyTier(
                3 if near else 4,
                nearness=chosen,
                unmet_conditions=chosen["unmet_count"] if chosen else None,
                price_gap=chosen["price_gap"] if chosen else None,
            )
        else:
            tiers[item_id] = DailyTier(5)
    return tiers


def compose_action_tier_rows(
    db: Session,
    daily: dict[int, DailyTier],
    holding_states: dict[int, str] | None = None,
) -> list[ActionTierRow]:
    """Apply holdings, the watchlist and names to the daily tiers, sorted."""

    held_ids, unknown_ids, recorded_ids = position_holding_ids(db)
    holding_ids = held_ids | unknown_ids
    watch_ids: set[int] = set(
        db.scalars(
            select(Instrument.id).where(
                Instrument.status == "active", Instrument.is_watchlisted.is_(True)
            )
        ).all()
    )
    all_ids = recorded_ids | watch_ids | set(daily)
    if not all_ids:
        return []
    rows: list[ActionTierRow] = []
    for item_id, exchange, symbol, name, kind in db.execute(
        select(
            Instrument.id,
            Instrument.exchange,
            Instrument.symbol,
            Instrument.name,
            Instrument.instrument_type,
        ).where(Instrument.id.in_(all_ids), Instrument.status == "active")
    ).all():
        row = ActionTierRow(
            instrument_id=int(item_id),
            exchange=str(exchange),
            symbol=str(symbol),
            name=str(name),
            is_etf=kind == "etf",
            watchlisted=item_id in watch_ids,
            tier=5,
        )
        found = daily.get(item_id)
        if item_id in holding_ids:
            row.tier = 0
            row.holding_state = (holding_states or {}).get(item_id)
        elif found is not None:
            row.tier = found.tier
            row.candidate_rank = found.candidate_rank
            row.candidate_score = found.candidate_score
            row.group_rank = found.group_rank
            row.unmet_conditions = found.unmet_conditions
            row.price_gap = found.price_gap
            row.nearness = found.nearness
        rows.append(row)
    rows.sort(key=action_tier_sort_key)
    return rows


def action_tier_rows(
    db: Session, as_of: date | None, holding_states: dict[int, str] | None = None
) -> list[ActionTierRow]:
    """Return the action-center projection in action_tier_v1 order.

    Only small identity/status projections run here.  The expensive decision
    builder is called after the API has selected a page, so a 20-row request
    never evaluates every scoped instrument.  ``holding_states`` (instrument
    id -> action_state of its summary) orders tier 0; without it tier 0 is in
    code order.  Computed live; the pages read the stored daily part through
    ``app.action_tier_store`` (#476).
    """

    return compose_action_tier_rows(db, daily_action_tiers(db, as_of), holding_states)


def action_view_hidden_reason(
    row: ActionTierRow, view: str, include_etf: bool
) -> str | None:
    """Why ``view`` hides ``row`` (``etf``, or the tier key), None when listed.

    Holdings and the watchlist are listed in every view.  An ETF outside them
    is hidden first as an ETF, so each hidden row is counted once.
    """

    if row.tier == 0 or row.watchlisted:
        return None
    if row.is_etf and not include_etf:
        return "etf"
    if row.tier not in ACTION_VIEWS[view]:
        return ACTION_TIERS[row.tier].key
    return None


def build_decision_summaries(
    db: Session, instruments: Iterable[Instrument], as_of: date | None = None
) -> list[dict[str, Any]]:
    """``build_decision_summary`` of each instrument, in order, from one batch (#1664).

    The page's bars, chips, signals, groups, quality rows, positions, events
    and halts are read once for every instrument together; each summary then
    reads that context, so it equals the one built on its own.
    """

    if as_of is None:
        _run, as_of = latest_official_as_of(db)
    rows = list(instruments)
    if rows:
        _prepare_decision_context(db, as_of, [row.id for row in rows])
    return [build_decision_summary(db, row, as_of) for row in rows]


def prioritized_instrument_ids(db: Session, as_of: date | None) -> list[int]:
    """The action-center order (action_tier_v1) with tier 0 in code order."""

    return [row.instrument_id for row in action_tier_rows(db, as_of)]


def build_action_summaries(
    db: Session, as_of: date | None = None, instrument_ids: Iterable[int] | None = None
) -> list[dict[str, Any]]:
    if as_of is None:
        _run, as_of = latest_official_as_of(db)
    ids = (
        list(instrument_ids)
        if instrument_ids is not None
        else prioritized_instrument_ids(db, as_of)
    )
    if not ids:
        return []
    instruments = db.scalars(
        select(Instrument).where(Instrument.id.in_(ids), Instrument.status == "active")
    ).all()
    _prepare_decision_context(db, as_of, ids)
    by_id = {instrument.id: instrument for instrument in instruments}
    # The caller's order is the list order (action_tier_v1); a page is not
    # re-sorted, so pages concatenate to the whole list.
    summaries = [
        build_decision_summary(db, by_id[item_id], as_of)
        for item_id in dict.fromkeys(ids)
        if item_id in by_id
    ]
    # Defensive dedupe guarantees the product invariant even if a legacy
    # database contains overlapping membership or strategy rows.
    unique: dict[tuple[str, str, str | None], dict[str, Any]] = {}
    for item in summaries:
        instrument = item.get("instrument") or {}
        key = (
            str(instrument.get("exchange")),
            str(instrument.get("symbol")),
            item.get("as_of"),
        )
        unique.setdefault(key, item)
    return list(unique.values())
