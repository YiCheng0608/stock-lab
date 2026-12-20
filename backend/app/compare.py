"""Two to five stocks side by side on one base date (Issue #1670, docs/spec/compare.md).

``build_comparison`` reads every stock of the request together: one statement per
table, whatever the number of stocks (the #1664 batch rule), never one read per stock.
Every value is of the base date or the latest before it; a value the stock does not
have is ``None`` with a reason code, never 0, and every value names its source and
its data date.  No value is a recommendation: nothing here ranks the stocks.

The clock is the TAIEX sessions: the base date is the latest TAIEX session on or before
the requested day (the navbar's data date by default), and "n sessions back" counts
TAIEX sessions, so every stock's windows start and end on the same days.
"""

from __future__ import annotations

import bisect
import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Sequence

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from .decision import latest_official_as_of
from .decision_market_reads import read_market_source, read_positive_price
from .latest_rows import ranked_ids
from .models import (
    ChipSnapshot,
    CorporateAction,
    GroupDailyScore,
    GroupMembership,
    Instrument,
    MarketBar,
    MonthlyRevenue,
    ThemeGroup,
    ValuationDaily,
)
from .trading_halts import covers, load_halts

MAX_STOCKS = 5
# Sessions each window spans (the base date is the last one).
RETURN_SESSIONS = 20
VOLUME_SESSIONS = 20
VOLATILITY_SESSIONS = 20
DRAWDOWN_SESSIONS = 60
CHIP_SESSIONS = 5
# The base date picker lists this many sessions up to the latest.
PICKER_SESSIONS = 60
# Bars read per stock: the longest window plus the session before it.
WINDOW_SESSIONS = DRAWDOWN_SESSIONS + 1
# A stock whose first bar is within this many days before the base date is a new listing.
NEW_LISTING_DAYS = 120
# Of 252 sessions a year: the 20-session volatility is annualized with it.
SESSIONS_PER_YEAR = 252
TAIEX_SYMBOLS = ("TAIEX", "TWII")

# Metric ids in display order, by section (the page reads this order).
SECTIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("relative_strength", ("rs_market_20d", "rs_group_20d")),
    ("price_volume", ("change_1d", "return_20d", "volume_ratio_20d")),
    ("chips", ("institutional_net_1d", "institutional_net_5d")),
    ("revenue", ("revenue_yoy",)),
    ("valuation", ("pe_ratio", "pb_ratio", "dividend_yield")),
    ("risk", ("volatility_20d", "max_drawdown_60d")),
)
METRICS = tuple(metric for _section, metrics in SECTIONS for metric in metrics)

# Reason codes of a missing value (the page words them, docs/UI_COPY_SPEC.md).
REASONS = frozenset(
    {
        "not_found",  # no such stock
        "no_base_date",  # no TAIEX session on or before the requested day
        "not_listed",  # no bar on or before the base date
        "halted",  # an official stop or a suspended bar on the base date
        "no_bar",  # no bar on the base date, no stop on record
        "new_listing",  # listed too recently for the window
        "short_history",  # fewer bars than the window, not a new listing
        "window_gap",  # a session of the window has no bar
        "taiex_missing",  # TAIEX lacks a session of the window
        "not_applicable",  # an ETF: no revenue, valuation or industry
        "no_group",  # in no official industry on the base date
        "group_not_scored",  # the industry has no score on the base date
        "not_published",  # the source has no row for the base date (yet)
        "source_blank",  # the source's row leaves the value blank
    }
)


def parse_stock_keys(raw: str) -> list[tuple[str, str]]:
    """``TWSE:2330,TPEx:6488`` (comma-joined) as (exchange, symbol) pairs.

    Order kept, repeats dropped.  Raises ``ValueError`` on a malformed key or more
    than ``MAX_STOCKS``.
    """

    keys: list[tuple[str, str]] = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        exchange, sep, symbol = part.partition(":")
        exchange, symbol = exchange.strip(), symbol.strip()
        if not sep or not exchange or not symbol:
            raise ValueError(f"stock {part!r} is not EXCHANGE:SYMBOL")
        if len(exchange) > 20 or len(symbol) > 30:
            raise ValueError(f"stock {part!r} is too long")
        if (exchange, symbol) not in keys:
            keys.append((exchange, symbol))
    if not keys:
        raise ValueError("no stock given")
    if len(keys) > MAX_STOCKS:
        raise ValueError(f"at most {MAX_STOCKS} stocks")
    return keys


@dataclass
class _Bar:
    trading_date: date
    close: float | None
    volume: int | None
    is_suspended: bool
    source: str | None


def _metric(
    value: float | None = None,
    *,
    as_of: date | None = None,
    source: str | None = None,
    reason: str | None = None,
    detail: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if value is not None and not math.isfinite(value):
        value, reason = None, reason or "source_blank"
    if value is None and reason is None:
        reason = "not_published"
    assert reason is None or reason in REASONS, reason
    return {
        "value": value,
        "as_of": as_of.isoformat() if as_of else None,
        "source": source,
        "reason": None if value is not None else reason,
        "detail": detail,
    }


def _missing_all(reason: str) -> dict[str, dict[str, Any]]:
    return {metric: _metric(reason=reason) for metric in METRICS}


def _taiex_id(db: Session) -> int | None:
    return db.scalar(
        select(Instrument.id)
        .where(
            Instrument.exchange == "TWSE",
            Instrument.instrument_type == "index",
            Instrument.status == "active",
            Instrument.symbol.in_(TAIEX_SYMBOLS),
        )
        .order_by(Instrument.symbol, Instrument.id)
        .limit(1)
    )


def _taiex_sessions(db: Session, taiex_id: int, until: date, limit: int) -> list[date]:
    days = db.scalars(
        select(MarketBar.trading_date)
        .where(MarketBar.instrument_id == taiex_id, MarketBar.trading_date <= until)
        .order_by(MarketBar.trading_date.desc())
        .limit(limit)
    ).all()
    return sorted(day for day in days if isinstance(day, date))


def _action_factors(
    actions: Sequence[CorporateAction], bars: Sequence[_Bar]
) -> list[float]:
    """``worker.pipeline._action_factor_by_bar`` of prefetched actions (one read for all stocks).

    The same factor per bar: the actions effective on the bar's day, the cash dividend's
    fallback reference price from the last bar before the action.
    ``test_compare.test_the_factors_equal_the_pipelines`` holds the two equal.
    """

    from worker.pipeline import _corporate_action_factor, _safe_float

    if not bars:
        return []
    fallback: dict[date, float] = {}
    for action in actions:
        if action.reference_price is not None:
            continue
        previous = next(
            (
                bar
                for bar in reversed(bars)
                if bar.trading_date < action.action_date
                and _safe_float(bar.close) is not None
            ),
            None,
        )
        if previous and previous.close and previous.close > 0:
            fallback[action.action_date] = previous.close
    dates = [action.action_date for action in actions]
    by_prefix: dict[int, float] = {}
    factors = []
    for bar in bars:
        prefix = bisect.bisect_right(dates, bar.trading_date)
        if prefix not in by_prefix:
            factor, _applied = _corporate_action_factor(
                list(actions[:prefix]), fallback_reference_prices=fallback
            )
            by_prefix[prefix] = factor if math.isfinite(factor) and factor > 0 else 1.0
        factors.append(by_prefix[prefix])
    return factors


def _adjusted_closes(
    bars: Sequence[_Bar], actions: Sequence[CorporateAction]
) -> dict[date, float]:
    """Closes on the base date's price basis (the factor theme_heat and the group scores use)."""

    factors = _action_factors(actions, bars)
    if not factors:
        return {}
    base = factors[-1]
    closes = {}
    for bar, factor in zip(bars, factors):
        if bar.close is not None and factor > 0:
            closes[bar.trading_date] = bar.close * base / factor
    return closes


def _window_closes(
    closes: dict[date, float], sessions: Sequence[date], count: int
) -> tuple[list[float] | None, int]:
    """The closes of the last ``count + 1`` sessions, or None and the number missing."""

    window = sessions[-(count + 1) :]
    values = [closes.get(day) for day in window]
    missing = sum(value is None for value in values)
    if len(window) < count + 1 or missing:
        return None, missing
    return [value for value in values if value is not None], 0


def _recently_listed(
    listed_on: date | None, first_bar: date | None, since: date, base: date
) -> bool:
    """Listed after ``since``: the instrument's listing date when the directory has
    one; otherwise its first bar, within ``NEW_LISTING_DAYS`` of the base date."""

    if listed_on is not None:
        return listed_on > since
    return first_bar is not None and first_bar >= base - timedelta(
        days=NEW_LISTING_DAYS
    )


def _history_reason(
    first_bar: date | None,
    sessions: Sequence[date],
    count: int,
    missing: int,
    base: date,
    listed_on: date | None = None,
) -> tuple[str, dict[str, Any]]:
    """Why a ``count``-session window of a stock with a bar on the base date is incomplete."""

    window = sessions[-(count + 1) :]
    if len(window) < count + 1:
        return "taiex_missing", {"need": count + 1, "have": len(window)}
    if first_bar is not None and first_bar > window[0]:
        have = sum(day >= first_bar for day in window)
        if _recently_listed(listed_on, first_bar, window[0], base):
            return "new_listing", {"need": count + 1, "have": have}
        return "short_history", {"need": count + 1, "have": have}
    return "window_gap", {"missing": missing, "sessions": count + 1}


def build_comparison(
    db: Session, keys: Sequence[tuple[str, str]], requested: date | None = None
) -> dict[str, Any]:
    run, latest = latest_official_as_of(db)
    taiex_id = _taiex_id(db)
    picker_until = latest or requested
    picker = (
        _taiex_sessions(db, taiex_id, picker_until, PICKER_SESSIONS)
        if taiex_id is not None and picker_until is not None
        else []
    )
    until = requested if requested is not None else latest
    if until is not None and latest is not None and until > latest:
        until = latest
    sessions = (
        _taiex_sessions(db, taiex_id, until, WINDOW_SESSIONS)
        if taiex_id is not None and until is not None
        else []
    )
    base = sessions[-1] if sessions else None

    conditions = [
        and_(Instrument.exchange == exchange, Instrument.symbol == symbol)
        for exchange, symbol in keys
    ]
    found: dict[tuple[str, str], Instrument] = {}
    for row in db.scalars(
        select(Instrument).where(or_(*conditions)).order_by(Instrument.id)
    ).all():
        found.setdefault((row.exchange, row.symbol), row)
    instruments = [found[key] for key in keys if key in found]
    ids = [row.id for row in instruments]

    items_by_key: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}
    if base is not None and ids:
        items_by_key = _metrics(db, instruments, taiex_id, sessions, base)

    items = []
    for key in keys:
        instrument = found.get(key)
        if instrument is None:
            metrics = _missing_all("not_found")
        elif base is None:
            metrics = _missing_all("no_base_date")
        else:
            metrics = items_by_key[key]
        items.append(
            {
                "key": f"{key[0]}:{key[1]}",
                "instrument": None
                if instrument is None
                else {
                    "exchange": instrument.exchange,
                    "symbol": instrument.symbol,
                    "name": instrument.name,
                    "instrument_type": instrument.instrument_type,
                    "industry": instrument.industry,
                },
                "metrics": metrics,
            }
        )
    return {
        "as_of": base.isoformat() if base else None,
        "requested_as_of": requested.isoformat() if requested else None,
        "latest_as_of": latest.isoformat() if latest else None,
        "data_as_of": run.data_as_of if run else None,
        "sessions": [day.isoformat() for day in reversed(picker)],
        "sections": [
            {"id": section, "metrics": list(metrics)} for section, metrics in SECTIONS
        ],
        "items": items,
    }


def _metrics(
    db: Session,
    instruments: Sequence[Instrument],
    taiex_id: int | None,
    sessions: Sequence[date],
    base: date,
) -> dict[tuple[str, str], dict[str, dict[str, Any]]]:
    ids = [row.id for row in instruments]
    start = sessions[0]

    # Bars of the window, the stocks' and TAIEX's together.
    bars: dict[int, list[_Bar]] = defaultdict(list)
    read_ids = ids + ([taiex_id] if taiex_id is not None else [])
    for row in db.execute(
        select(
            MarketBar.instrument_id,
            MarketBar.trading_date,
            MarketBar.close,
            MarketBar.volume,
            MarketBar.is_suspended,
            MarketBar.source,
        )
        .where(
            MarketBar.instrument_id.in_(read_ids),
            MarketBar.trading_date >= start,
            MarketBar.trading_date <= base,
        )
        .order_by(MarketBar.instrument_id, MarketBar.trading_date)
    ).all():
        bars[row.instrument_id].append(
            _Bar(
                trading_date=row.trading_date,
                close=read_positive_price(row.close),
                volume=row.volume if type(row.volume) is int else None,
                is_suspended=bool(row.is_suspended),
                source=read_market_source(row.source),
            )
        )
    # Each stock's first bar on or before the base date: not listed yet, or new.
    first_bars = dict(
        db.execute(
            select(MarketBar.instrument_id, func.min(MarketBar.trading_date))
            .where(MarketBar.instrument_id.in_(ids), MarketBar.trading_date <= base)
            .group_by(MarketBar.instrument_id)
        ).all()
    )
    actions: dict[int, list[CorporateAction]] = defaultdict(list)
    for action in db.scalars(
        select(CorporateAction)
        .where(
            CorporateAction.instrument_id.in_(ids), CorporateAction.action_date <= base
        )
        .order_by(
            CorporateAction.instrument_id,
            CorporateAction.action_date,
            CorporateAction.id,
        )
    ).all():
        actions[action.instrument_id].append(action)
    halts = load_halts(db, ids, base, base)

    # The official industry and its score on the base date.
    industries: dict[int, tuple[ThemeGroup, GroupDailyScore | None]] = {}
    for group, membership, score in db.execute(
        select(ThemeGroup, GroupMembership, GroupDailyScore)
        .join(GroupMembership, GroupMembership.group_id == ThemeGroup.id)
        .outerjoin(
            GroupDailyScore,
            and_(
                GroupDailyScore.group_id == ThemeGroup.id,
                GroupDailyScore.trading_date == base,
            ),
        )
        .where(
            ThemeGroup.active.is_(True),
            ThemeGroup.group_type == "official_industry",
            GroupMembership.instrument_id.in_(ids),
            GroupMembership.role == "member",
            GroupMembership.valid_from <= base,
            or_(GroupMembership.valid_to.is_(None), GroupMembership.valid_to >= base),
        )
        .order_by(GroupMembership.instrument_id, ThemeGroup.id)
    ).all():
        industries.setdefault(membership.instrument_id, (group, score))

    chip_days = sessions[-CHIP_SESSIONS:]
    chips: dict[int, dict[date, ChipSnapshot]] = defaultdict(dict)
    for chip in db.scalars(
        select(ChipSnapshot).where(
            ChipSnapshot.instrument_id.in_(ids),
            ChipSnapshot.trading_date.in_(chip_days),
        )
    ).all():
        chips[chip.instrument_id][chip.trading_date] = chip

    revenues: dict[int, MonthlyRevenue] = {
        row.instrument_id: row
        for row in db.scalars(
            select(MonthlyRevenue).where(
                MonthlyRevenue.id.in_(
                    ranked_ids(
                        MonthlyRevenue.id,
                        partition_by=MonthlyRevenue.instrument_id,
                        order_by=(
                            MonthlyRevenue.revenue_month.desc(),
                            MonthlyRevenue.id.desc(),
                        ),
                        where=(
                            MonthlyRevenue.instrument_id.in_(ids),
                            MonthlyRevenue.announcement_date <= base,
                        ),
                    )
                )
            )
        ).all()
    }
    valuations: dict[int, ValuationDaily] = {}
    for row in db.scalars(
        select(ValuationDaily)
        .where(
            ValuationDaily.instrument_id.in_(ids), ValuationDaily.trading_date == base
        )
        .order_by(ValuationDaily.instrument_id, ValuationDaily.id)
    ).all():
        valuations.setdefault(row.instrument_id, row)

    taiex_closes = {
        bar.trading_date: bar.close
        for bar in bars.get(taiex_id, [])  # type: ignore[arg-type]
        if bar.close is not None
    }
    taiex_source = next(
        (bar.source for bar in reversed(bars.get(taiex_id, [])) if bar.source),  # type: ignore[arg-type]
        None,
    )

    result = {}
    for instrument in instruments:
        result[(instrument.exchange, instrument.symbol)] = _stock_metrics(
            instrument,
            bars.get(instrument.id, []),
            first_bars.get(instrument.id),
            actions.get(instrument.id, []),
            any(covers(row, base) for row in halts.get(instrument.id, [])),
            industries.get(instrument.id),
            chips.get(instrument.id, {}),
            revenues.get(instrument.id),
            valuations.get(instrument.id),
            taiex_closes,
            taiex_source,
            sessions,
            base,
        )
    return result


def _return(closes: list[float]) -> float:
    return closes[-1] / closes[0] - 1


def _stock_metrics(
    instrument: Instrument,
    bars: list[_Bar],
    first_bar: date | None,
    actions: list[CorporateAction],
    halted: bool,
    industry: tuple[ThemeGroup, GroupDailyScore | None] | None,
    chips: dict[date, ChipSnapshot],
    revenue: MonthlyRevenue | None,
    valuation: ValuationDaily | None,
    taiex_closes: dict[date, float],
    taiex_source: str | None,
    sessions: Sequence[date],
    base: date,
) -> dict[str, dict[str, Any]]:
    is_etf = instrument.instrument_type == "etf"
    base_bar = next((bar for bar in bars if bar.trading_date == base), None)
    # Why the stock has no price on the base date; None when it has one.
    if first_bar is None:
        price_reason: str | None = "not_listed"
    elif (
        base_bar is not None and base_bar.is_suspended or (base_bar is None and halted)
    ):
        price_reason = "halted"
    elif base_bar is None or base_bar.close is None:
        price_reason = "no_bar"
    else:
        price_reason = None
    source = base_bar.source if base_bar else None
    closes = _adjusted_closes(bars, actions) if price_reason is None else {}
    out: dict[str, dict[str, Any]] = {}

    def window(
        count: int,
    ) -> tuple[list[float] | None, str | None, dict[str, Any] | None]:
        if price_reason is not None:
            return None, price_reason, None
        values, missing = _window_closes(closes, sessions, count)
        if values is not None:
            return values, None, None
        reason, detail = _history_reason(
            first_bar, sessions, count, missing, base, instrument.listing_date
        )
        return None, reason, detail

    def price_metric(name: str, count: int, compute) -> None:
        values, reason, detail = window(count)
        out[name] = (
            _metric(compute(values), as_of=base, source=source)
            if values is not None
            else _metric(reason=reason, detail=detail)
        )

    price_metric("change_1d", 1, _return)
    price_metric("return_20d", RETURN_SESSIONS, _return)

    # Relative strength: the stock's 20-session return less TAIEX's, then less the
    # industry's mean excess (the group score's relative_return_20d).
    values, reason, detail = window(RETURN_SESSIONS)
    taiex_window = [taiex_closes.get(day) for day in sessions[-(RETURN_SESSIONS + 1) :]]
    excess: float | None = None
    if values is None:
        out["rs_market_20d"] = _metric(reason=reason, detail=detail)
    elif len(taiex_window) < RETURN_SESSIONS + 1 or any(
        v is None for v in taiex_window
    ):
        out["rs_market_20d"] = _metric(reason="taiex_missing")
    else:
        excess = _return(values) - (taiex_window[-1] / taiex_window[0] - 1)  # type: ignore[operator]
        out["rs_market_20d"] = _metric(
            excess,
            as_of=base,
            source=" + ".join(dict.fromkeys(s for s in (source, taiex_source) if s)),
        )
    if is_etf:
        out["rs_group_20d"] = _metric(reason="not_applicable")
    elif industry is None:
        out["rs_group_20d"] = _metric(reason="no_group")
    else:
        group, score = industry
        group_detail = {
            "group_id": group.id,
            "group_name": group.display_name_zh or group.name,
        }
        if score is None or score.relative_return_20d is None:
            out["rs_group_20d"] = _metric(
                reason="group_not_scored", detail=group_detail
            )
        elif excess is None:
            out["rs_group_20d"] = _metric(
                reason=out["rs_market_20d"]["reason"],
                detail={**group_detail, **(out["rs_market_20d"]["detail"] or {})},
            )
        else:
            out["rs_group_20d"] = _metric(
                excess - score.relative_return_20d,
                as_of=base,
                source="group_daily_scores",
                detail=group_detail,
            )

    # Volume: the base date's against the mean of the 20 sessions before it.
    if price_reason is not None:
        out["volume_ratio_20d"] = _metric(reason=price_reason)
    else:
        volumes = {bar.trading_date: bar.volume for bar in bars}
        before = sessions[-(VOLUME_SESSIONS + 1) : -1]
        prior = [volumes.get(day) for day in before]
        today = volumes.get(base)
        if today is None:
            out["volume_ratio_20d"] = _metric(reason="source_blank")
        elif len(before) < VOLUME_SESSIONS or any(v is None for v in prior):
            missing = sum(v is None for v in prior)
            reason, detail = _history_reason(
                first_bar,
                sessions,
                VOLUME_SESSIONS,
                missing,
                base,
                instrument.listing_date,
            )
            out["volume_ratio_20d"] = _metric(reason=reason, detail=detail)
        else:
            mean = sum(prior) / VOLUME_SESSIONS  # type: ignore[arg-type]
            out["volume_ratio_20d"] = (
                _metric(today / mean, as_of=base, source=source)
                if mean > 0
                else _metric(reason="source_blank")
            )

    # Risk: the daily returns' standard deviation over 20 sessions, annualized; the
    # largest fall from a running high over 60 sessions.
    def volatility(values: list[float]) -> float:
        returns = [values[i] / values[i - 1] - 1 for i in range(1, len(values))]
        mean = sum(returns) / len(returns)
        variance = sum((r - mean) ** 2 for r in returns) / (len(returns) - 1)
        return math.sqrt(variance) * math.sqrt(SESSIONS_PER_YEAR)

    def drawdown(values: list[float]) -> float:
        peak, worst = values[0], 0.0
        for value in values:
            peak = max(peak, value)
            worst = min(worst, value / peak - 1)
        return worst

    price_metric("volatility_20d", VOLATILITY_SESSIONS, volatility)
    price_metric("max_drawdown_60d", DRAWDOWN_SESSIONS, drawdown)

    # Chips: foreign + trust + dealer net shares, the base date and 5 sessions.
    def net(chip: ChipSnapshot | None) -> float | None:
        if chip is None:
            return None
        parts = (chip.foreign_buy, chip.trust_buy, chip.dealer_buy)
        if any(part is None for part in parts):
            return None
        return float(sum(parts))  # type: ignore[arg-type]

    def chip_reason(chip: ChipSnapshot | None) -> str:
        # A stop or no listing explains every gap; a row without the institutional
        # file (margin only) is the same as no row; a row of that file with a blank
        # value is the source's blank.
        if price_reason in {"not_listed", "halted"}:
            return price_reason
        if chip is not None and chip.institutional_source:
            return "source_blank"
        return "not_published"

    base_chip = chips.get(base)
    chip_source = base_chip.institutional_source if base_chip else None
    value = net(base_chip)
    reason = None if value is not None else chip_reason(base_chip)
    named = value is not None or reason == "source_blank"
    out["institutional_net_1d"] = _metric(
        value,
        as_of=base if named else None,
        source=chip_source if named else None,
        reason=reason,
    )
    chip_days = sessions[-CHIP_SESSIONS:]
    nets = [net(chips.get(day)) for day in chip_days]
    if len(chip_days) == CHIP_SESSIONS and all(v is not None for v in nets):
        out["institutional_net_5d"] = _metric(
            float(sum(nets)),  # type: ignore[arg-type]
            as_of=base,
            source=chip_source,
            detail={"from": chip_days[0].isoformat()},
        )
    else:
        missing_day = next((day for day, v in zip(chip_days, nets) if v is None), None)
        reason = chip_reason(chips.get(missing_day) if missing_day else None)
        if (
            price_reason is None
            and first_bar is not None
            and chip_days
            and first_bar > chip_days[0]
            and _recently_listed(instrument.listing_date, first_bar, chip_days[0], base)
        ):
            reason = "new_listing"
        blank = chips.get(missing_day) if reason == "source_blank" else None
        out["institutional_net_5d"] = _metric(
            reason=reason,
            as_of=missing_day if blank else None,
            source=blank.institutional_source if blank else None,
            detail={"missing": sum(v is None for v in nets), "sessions": CHIP_SESSIONS},
        )

    # Revenue: the latest month announced on or before the base date.
    if is_etf:
        out["revenue_yoy"] = _metric(reason="not_applicable")
    elif revenue is None:
        out["revenue_yoy"] = _metric(
            reason="new_listing"
            if first_bar is not None
            and _recently_listed(
                instrument.listing_date,
                first_bar,
                base - timedelta(days=NEW_LISTING_DAYS),
                base,
            )
            else "not_listed"
            if first_bar is None
            else "not_published"
        )
    else:
        month = revenue.revenue_month
        out["revenue_yoy"] = _metric(
            revenue.yoy / 100 if revenue.yoy is not None else None,
            as_of=month,
            source=revenue.source,
            reason="source_blank" if revenue.yoy is None else None,
            detail={
                "revenue_month": month.isoformat(),
                "announcement_date": revenue.announcement_date.isoformat(),
            },
        )

    # Valuation: the exchange's own figures of the base date.
    for name, field in (
        ("pe_ratio", "pe_ratio"),
        ("pb_ratio", "pb_ratio"),
        ("dividend_yield", "dividend_yield"),
    ):
        if is_etf:
            out[name] = _metric(reason="not_applicable")
        elif valuation is None:
            out[name] = _metric(
                reason=price_reason
                if price_reason in {"not_listed", "halted"}
                else "not_published"
            )
        else:
            raw = getattr(valuation, field)
            value = None if raw is None else float(raw)
            if name == "dividend_yield" and value is not None:
                value = value / 100  # the source prints percent
            out[name] = _metric(
                value,
                as_of=valuation.trading_date,
                source=valuation.source,
                reason="source_blank" if value is None else None,
                detail={"report_period": valuation.report_period}
                if valuation.report_period
                else None,
            )

    return {metric: out[metric] for metric in METRICS}
