"""Daily/weekly K-line payload with technical indicators for one instrument.

Daily indicators are read from technical_indicators (written by the batch);
weekly bars are aggregated from the stored daily bars and their indicators are
recomputed on the weekly series with the same formulas (app.indicators).
"""

from __future__ import annotations

from datetime import date, timezone
from typing import Any

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from worker.indicator_batch import SOURCE as INDICATOR_SOURCE
from worker.indicator_batch import load_indicator_bars

from .domain import US_INDEX_EXCHANGE, US_INDEXES
from .indicators import (
    FIELDS,
    INDICATOR_VERSION,
    PARAMETERS,
    PRICE_BASIS,
    REQUIRED_BARS,
    aggregate_weekly,
    compute_indicators,
)
from .market_change import adjacent_change, traded_close
from .market_overview import us_rejected
from .models import CorporateAction, Instrument, MarketBar, TechnicalIndicator

NOT_COMPUTED = "not_computed"
DEFAULT_LIMIT = 250
MAX_LIMIT = 1500


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def _daily(
    db: Session, instrument: Instrument, limit: int
) -> tuple[list[dict[str, Any]], str | None]:
    bars = list(
        reversed(
            db.scalars(
                select(MarketBar)
                .where(MarketBar.instrument_id == instrument.id)
                .order_by(desc(MarketBar.trading_date))
                .limit(limit)
            ).all()
        )
    )
    if not bars:
        return [], None
    stored = {
        row.trading_date: row
        for row in db.scalars(
            select(TechnicalIndicator).where(
                TechnicalIndicator.instrument_id == instrument.id,
                TechnicalIndicator.formula_version == INDICATOR_VERSION,
                # A row of an older basis is not this payload's price_basis;
                # it reads as not computed until the batch replaces it (#394).
                TechnicalIndicator.price_basis == PRICE_BASIS,
                TechnicalIndicator.trading_date >= bars[0].trading_date,
                TechnicalIndicator.trading_date <= bars[-1].trading_date,
            )
        ).all()
    }
    computed_at = max((row.computed_at for row in stored.values()), default=None)
    items = []
    for bar in bars:
        row = stored.get(bar.trading_date)
        item: dict[str, Any] = {
            "date": bar.trading_date.isoformat(),
            "open": bar.open,
            "high": bar.high,
            "low": bar.low,
            "close": bar.close,
            "volume": bar.volume,
            "source": bar.source,
            "is_suspended": bool(bar.is_suspended),
            # Why open/high/low are empty on an index day (Issue #552).
            "price_reason": bar.price_reason,
            # Futures rows only (TX near month); null elsewhere.
            "contract_month": bar.contract_month,
            "open_interest": bar.open_interest,
            "settlement_price": bar.settlement_price,
            "bar_count": row.bar_count if row else None,
        }
        for name in FIELDS:
            item[name] = getattr(row, name) if row else None
        item["reasons"] = (
            dict(row.null_reasons or {})
            if row
            else {name: NOT_COMPUTED for name in FIELDS}
        )
        items.append(item)
    # computed_at is UTC-naive (worker.indicator_batch); send it with its offset.
    if computed_at is not None:
        computed_at = computed_at.replace(tzinfo=timezone.utc)
    return items, _iso(computed_at)


def _latest_change(
    db: Session, instrument: Instrument, items: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """``adjacent_change`` of the latest traded daily bar, for the page header (#475).

    The header computes its change from the bars, but only this says why there
    is none: ``no_previous_close`` or ``first_trading_day``, the same status as
    the candidate and theme member ``market``.  A US index whose row before the
    latest bar was left out (#1888) has no change either: ``no_previous_close``,
    or the header would take the bar before that as the previous day.
    """

    if not items:
        return None
    bar = db.scalar(
        select(MarketBar)
        .where(
            MarketBar.instrument_id == instrument.id,
            MarketBar.is_suspended.is_not(True),
            MarketBar.close > 0,
        )
        .order_by(desc(MarketBar.trading_date))
        .limit(1)
    )
    if traded_close(bar) is None:
        return None
    change = adjacent_change(
        db,
        instrument.id,
        bar.trading_date,
        bar,
        {},
        listing_date=instrument.listing_date,
    )
    if _base_rejected(db, instrument, bar.trading_date):
        change.update(change=None, change_pct=None, change_status="no_previous_close")
    return change


def _base_rejected(db: Session, instrument: Instrument, latest: date) -> bool:
    series = next((s for s in US_INDEXES if s.symbol == instrument.symbol), None)
    if instrument.exchange != US_INDEX_EXCHANGE or series is None:
        return False
    previous = db.scalar(
        select(func.max(MarketBar.trading_date)).where(
            MarketBar.instrument_id == instrument.id, MarketBar.trading_date < latest
        )
    )
    return "change_reason" in us_rejected(db, series, previous, latest)


def _weekly(
    db: Session, instrument: Instrument, limit: int
) -> tuple[list[dict[str, Any]], list[str]]:
    has_actions = (
        db.scalar(
            select(CorporateAction.id)
            .where(CorporateAction.instrument_id == instrument.id)
            .limit(1)
        )
        is not None
    )
    daily = load_indicator_bars(db, instrument.id, None, with_actions=has_actions)
    weeks = aggregate_weekly(daily)
    points = compute_indicators(week.calc for week in weeks)
    week_sources: dict[tuple[int, int], set[str]] = {}
    for trading_date, source in db.execute(
        select(MarketBar.trading_date, MarketBar.source).where(
            MarketBar.instrument_id == instrument.id
        )
    ).all():
        week_sources.setdefault(trading_date.isocalendar()[:2], set()).add(source)
    items = []
    for week, point in list(zip(weeks, points))[-limit:]:
        item: dict[str, Any] = {
            "date": week.week_end.isoformat(),
            "week_start": week.week_start.isoformat(),
            "week_end": week.week_end.isoformat(),
            "trading_days": week.trading_days,
            "open": week.open,
            "high": week.high,
            "low": week.low,
            "close": week.close,
            "volume": week.volume,
            # A week with a day the source gave without open/high/low (the
            # close-only US indexes, Issue #547) keeps its close only.
            "price_reason": "source_missing_ohlc" if week.open is None else None,
            "sources": sorted(week_sources.get(week.week_end.isocalendar()[:2], ())),
            "bar_count": point.bar_count,
            **point.values,
            "reasons": dict(point.reasons),
        }
        items.append(item)
    return items, sorted({source for item in items for source in item["sources"]})


def build_stock_bars(
    db: Session, instrument: Instrument, *, interval: str, limit: int
) -> dict[str, Any]:
    if interval == "week":
        items, sources = _weekly(db, instrument, limit)
        computed_at = None
        indicator_source = f"{INDICATOR_SOURCE}:weekly_on_request"
        latest_change = None
    else:
        items, computed_at = _daily(db, instrument, limit)
        sources = sorted({item["source"] for item in items})
        indicator_source = f"{INDICATOR_SOURCE}:technical_indicators"
        latest_change = _latest_change(db, instrument, items)
    return {
        "instrument": {
            "id": instrument.id,
            "exchange": instrument.exchange,
            "symbol": instrument.symbol,
            "name": instrument.name,
            "instrument_type": instrument.instrument_type,
        },
        "interval": interval,
        "limit": limit,
        "count": len(items),
        "data_as_of": items[-1]["date"] if items else None,
        "sources": sources,
        "indicators": {
            "formula_version": INDICATOR_VERSION,
            "price_basis": PRICE_BASIS,
            "parameters": PARAMETERS,
            "required_bars": REQUIRED_BARS,
            "fields": list(FIELDS),
            "source": indicator_source,
            "computed_at": computed_at,
        },
        "latest_change": latest_change,
        "bars": items,
    }
