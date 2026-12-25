"""The input of the AI list (Issue #1145, docs/spec/ai_list.md).

``premarket_input.build`` (the same snapshot as ``premarket_v1``: nothing after D
08:15, the candidate pool and its news), plus each candidate's ``level_facts``
(``ai_list_facts_v1``, #1142 2/4 「輸入要補的事實」): the price facts the AI's
levels must cite, all on the list date T and before, nothing of D.

- **Basis**: T's raw prices.  A bar before a corporate action inside the window
  is put on T's basis with the factor ``pipeline._corporate_action_factor`` gives
  the tracking (the actions after the bar through T; without an official
  reference price, the close before the action).  ``corporate_action_in_window``
  marks a window with one; ``corporate_action_on_session`` an action dated after
  T through D (D's limits then differ from the ones here).
- **Facts**: ``ma5``/``ma10``/``ma20``/``ma60`` of the closes; ``high_20``,
  ``low_20``, ``high_60``, ``low_60`` (high or low, else close) with their dates;
  ``atr14``, the simple mean of 14 true ranges; ``volume_node_60``, the band of
  the 60-bar range cut in VOLUME_BINS with the most volume, each bar's volume put
  at its typical price (H+L+C)/3; D's ``limit_up``/``limit_down``
  (``levels.price_limits``, null for an ETF) and ``tick`` at T's close on D's
  ladder, with ``instrument_type`` (the ladder's kind).  A fact without enough bars is null; a stock without T's bar is
  ``{"status": "missing"}`` and cannot be picked.

``ai_list_facts_v2`` (the hold list ``ai_hold_v1``, #1230) is v1 with 240 bars
more: ``high_240`` and ``low_240`` too, and they are price fields a level may
stand on.  v1 is kept as it was for the stored ``ai_list_v1`` rows.

The hold list also gets ``hold_inputs`` (#1223 評估 2/3 第 3 節), all known on T:
each candidate's ``revenue`` (the last REVENUE_MONTHS months announced by T, with
their year-over-year change in percent), ``fundamental`` (the latest quarter
announced by T: EPS and ROE), ``ranks`` (its rank on T's 主流族群 list and on the
H2 and X4 lists, null when not on one), ``chips_20d`` (the institutions' net lots
over the last CHIP_DAYS_HOLD chip days) and ``theme_heat`` (its groups' heat and
rank on T).  ``hold_lists`` says whether each list of T exists, and
``input_gaps`` names what the input does not give: no data for it in the
production database (valuation, quarterly statements) or not collected (ADR,
securities lending; #1223 Q5 A, Q6 A).  Nothing is filled in for a missing value.

The challengers read a copy with more: ``with_activity`` (#1619: valuation,
securities lending, day trading) and, for the second ones, ``with_statements`` on
top of it (#1741: ``quarterly_statements``) and, for the third, ``with_adr`` on top
of both (#1792: the US-listed ADR's move since the US close before the list date).

The previous AI list is not given (#1142 2/4 Q2-1 A): each day is read on its own.
"""

from __future__ import annotations

import copy
from collections import Counter
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from typing import Any

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.models import (
    ChipSnapshot,
    CorporateAction,
    FundamentalSnapshot,
    Instrument,
    MainstreamItem,
    MainstreamRun,
    MarketBar,
    MonthlyRevenue,
    QuarterlyStatement,
    RawPayload,
    StrategyListItem,
    StrategyListRun,
    ThemeHeatRun,
    ThemeHeatScore,
    UsAdrDaily,
)
from app.h2_list import H2_VERSION
from app.strategies import levels as lv
from app.x4_list import X4_VERSION, latest_quarter

from . import premarket_input
from .pipeline import _corporate_action_factor
from .premarket_input import PRICE_BASIS, SHARES_PER_LOT, Snapshot
from .us_adr_bars import ADR_BY_STOCK, WINDOW_DAYS, Adr, rejected_days
from .us_index_bars import expected_session

FACT_VERSION = "ai_list_facts_v1"
FACT_VERSION_V2 = "ai_list_facts_v2"
BARS = 61  # T and the 60 sessions before it (ATR needs one before its 14)
VOLUME_BINS = 20
MA_WINDOWS = (5, 10, 20, 60)
EXTREME_WINDOWS = (20, 60)
ATR_WINDOW = 14
NODE_WINDOW = 60
# The price fields a level may cite as its base (refs[0]): the list date's bar and
# the price facts.  Not the moves, ratios or lots.
PRICE_FIELDS = ("open", "high", "low", "close")
FACT_PRICE_FIELDS = (
    "close",
    "ma5",
    "ma10",
    "ma20",
    "ma60",
    "high_20",
    "low_20",
    "high_60",
    "low_60",
    "volume_node_60.low",
    "volume_node_60.high",
    "limit_up",
    "limit_down",
)
FACT_PRICE_FIELDS_V2 = (
    *FACT_PRICE_FIELDS[: FACT_PRICE_FIELDS.index("low_60") + 1],
    "high_240",
    "low_240",
    *FACT_PRICE_FIELDS[FACT_PRICE_FIELDS.index("low_60") + 1 :],
)


@dataclass(frozen=True)
class FactSpec:
    """What one ``level_facts_version`` computes."""

    bars: int
    extremes: tuple[int, ...]
    price_fields: tuple[str, ...]


FACTS = {
    FACT_VERSION: FactSpec(BARS, EXTREME_WINDOWS, FACT_PRICE_FIELDS),
    # T and the 240 sessions before it: the 240-bar extremes need 240.
    FACT_VERSION_V2: FactSpec(241, (20, 60, 240), FACT_PRICE_FIELDS_V2),
}

# --- the hold list's inputs (#1230) ---------------------------------------------
REVENUE_MONTHS = 3
CHIP_DAYS_HOLD = 20
LIST_STRATEGIES = ("h2", "x4")
# Each list's current version: a run of another version on the day is not read.
LIST_VERSIONS = {"h2": H2_VERSION, "x4": X4_VERSION}
# fundamental_snapshots also has month rows (M01～M12, sources._mops_period_end).
QUARTER_PERIODS = ("Q1", "Q2", "Q3", "Q4")
# What the hold input does not give, as facts (#1223 評估 2/3 第 3 節, Q5 A, Q6 A).
NOT_GIVEN = (
    {"item": "valuation", "text": "本益比、淨值比、殖利率：正式資料庫無資料，未提供"},
    {
        "item": "quarterly_statements",
        "text": "季報的資產負債與現金流：正式資料庫無資料，未提供",
    },
    {"item": "adr", "text": "個股 ADR：未收集，未提供"},
    {"item": "securities_lending", "text": "借券：未收集，未提供"},
)
# A list of T the hold input reads, in an input gap when T has none.
HOLD_LIST_TEXT = {
    "mainstream": "主流族群名次",
    "h2": "H2 名次",
    "x4": "X4 名次",
    "theme_heat": "題材熱度",
}


def _r(value: float | None, digits: int = 2) -> float | None:
    return None if value is None else round(value, digits)


class _Bar:
    """One bar on T's basis (newest first in a window)."""

    __slots__ = ("day", "high", "low", "close", "volume")

    def __init__(self, bar: MarketBar, factor: float) -> None:
        close = bar.close
        self.day = bar.trading_date
        self.close = close * factor
        self.high = (bar.high if bar.high is not None else close) * factor
        self.low = (bar.low if bar.low is not None else close) * factor
        self.volume = bar.volume or 0


def rebased(
    raw: list[MarketBar], actions: list[CorporateAction]
) -> tuple[list[_Bar], bool]:
    """RAW (newest first, T first) on T's basis, and whether an action applied."""

    fallback: dict[date, float] = {}
    for action in actions:
        if action.reference_price is None:
            before = next(
                (bar for bar in raw if bar.trading_date < action.action_date), None
            )
            if before is not None and before.close and before.close > 0:
                fallback[action.action_date] = before.close
    out: list[_Bar] = []
    applied = False
    for bar in raw:
        later = [action for action in actions if action.action_date > bar.trading_date]
        factor, own = (
            _corporate_action_factor(later, fallback_reference_prices=fallback)
            if later
            else (1.0, False)
        )
        applied = applied or own
        out.append(_Bar(bar, factor))
    return out, applied


def moving_average(bars: list[_Bar], window: int) -> float | None:
    if len(bars) < window:
        return None
    return _r(sum(bar.close for bar in bars[:window]) / window)


def extreme(bars: list[_Bar], window: int, kind: str) -> dict[str, Any] | None:
    if len(bars) < window:
        return None
    part = bars[:window]
    # The latest bar of an equal extreme: max/min keep the first, the newest.
    bar = (
        max(part, key=lambda b: b.high)
        if kind == "high"
        else min(part, key=lambda b: b.low)
    )
    return {
        "price": _r(bar.high if kind == "high" else bar.low),
        "date": bar.day.isoformat(),
    }


def atr(bars: list[_Bar], window: int = ATR_WINDOW) -> float | None:
    """The simple mean of the last WINDOW true ranges (each needs the close before)."""

    if len(bars) < window + 1:
        return None
    ranges = []
    for index in range(window):
        bar, previous = bars[index], bars[index + 1]
        ranges.append(
            max(
                bar.high - bar.low,
                abs(bar.high - previous.close),
                abs(bar.low - previous.close),
            )
        )
    return _r(sum(ranges) / window, 3)


def volume_node(bars: list[_Bar], window: int = NODE_WINDOW) -> dict[str, Any] | None:
    if len(bars) < window:
        return None
    part = bars[:window]
    low = min(bar.low for bar in part)
    high = max(bar.high for bar in part)
    if high <= low:
        return None
    step = (high - low) / VOLUME_BINS
    sums = [0] * VOLUME_BINS
    for bar in part:
        typical = (bar.high + bar.low + bar.close) / 3
        sums[min(int((typical - low) / step), VOLUME_BINS - 1)] += bar.volume
    best = max(range(VOLUME_BINS), key=lambda index: sums[index])
    total = sum(sums) or 1
    return {
        "low": _r(low + best * step),
        "high": _r(low + (best + 1) * step),
        "share": round(sums[best] / total, 3),
        "window": window,
    }


def level_facts(
    db: Session,
    instrument: Instrument,
    list_date: date,
    session_date: date,
    version: str = FACT_VERSION,
) -> dict[str, Any]:
    """The price facts of INSTRUMENT on LIST_DATE for the session SESSION_DATE,
    as the ``level_facts_version`` VERSION computes them."""

    spec = FACTS[version]
    raw = list(
        db.scalars(
            select(MarketBar)
            .where(
                MarketBar.instrument_id == instrument.id,
                MarketBar.trading_date <= list_date,
            )
            .order_by(desc(MarketBar.trading_date))
            .limit(spec.bars)
        )
    )
    if not raw or raw[0].trading_date != list_date or not raw[0].close:
        return {"status": "missing"}
    actions = list(
        db.scalars(
            select(CorporateAction).where(
                CorporateAction.instrument_id == instrument.id,
                CorporateAction.action_date > raw[-1].trading_date,
                CorporateAction.action_date <= session_date,
            )
        )
    )
    in_window = [action for action in actions if action.action_date <= list_date]
    bars, _applied = rebased(raw, in_window)
    close = raw[0].close
    kind = instrument.instrument_type or "stock"
    inputs = SimpleNamespace(
        instrument_type=kind,
        close=close,
        exchange=instrument.exchange,
        next_session_date=session_date,
    )
    limits = lv.price_limits(inputs)
    _upper, tick = lv._band(
        lv._price(close), lv._ladder(kind, instrument.exchange, session_date)
    )
    facts: dict[str, Any] = {
        "version": version,
        "basis": "list_date_raw",
        "as_of": list_date.isoformat(),
        "instrument_type": kind,
        "close": close,
    }
    for window in MA_WINDOWS:
        facts[f"ma{window}"] = moving_average(bars, window)
    for window in spec.extremes:
        facts[f"high_{window}"] = extreme(bars, window, "high")
        facts[f"low_{window}"] = extreme(bars, window, "low")
    facts["atr14"] = atr(bars)
    facts["volume_node_60"] = volume_node(bars)
    facts["limit_up"] = limits[1] if limits else None
    facts["limit_down"] = limits[0] if limits else None
    facts["tick"] = float(tick)
    facts["corporate_action_in_window"] = bool(in_window)
    facts["corporate_action_on_session"] = len(actions) > len(in_window)
    return facts


# --- the hold list's inputs (#1230) ---------------------------------------------


def revenue_object(db: Session, instrument_id: int, list_date: date) -> dict[str, Any]:
    """The last REVENUE_MONTHS months announced by LIST_DATE, newest first."""

    rows = db.scalars(
        select(MonthlyRevenue)
        .where(
            MonthlyRevenue.instrument_id == instrument_id,
            MonthlyRevenue.announcement_date <= list_date,
        )
        .order_by(desc(MonthlyRevenue.revenue_month))
        .limit(REVENUE_MONTHS)
    ).all()
    if not rows:
        return {"status": "missing"}
    return {
        "months": [
            {
                "month": row.revenue_month.isoformat()[:7],
                "yoy_pct": None if row.yoy is None else round(row.yoy, 2),
                "announced": row.announcement_date.isoformat(),
                "source": row.source,
            }
            for row in rows
        ]
    }


def fundamental_object(
    db: Session, instrument_id: int, list_date: date
) -> dict[str, Any]:
    """The latest quarter announced by LIST_DATE (quarter rows only, Q1～Q4).

    ``fundamental_snapshots.eps`` is the year's cumulative EPS; ``eps`` is the
    quarter's own and ``eps_prior_year`` the same quarter's own a year earlier,
    both from ``app.x4_list.latest_quarter`` (null when the quarter before is
    not known or the quarter is stale); ``eps_ytd`` is the stored cumulative.
    """

    rows = db.scalars(
        select(FundamentalSnapshot)
        .where(
            FundamentalSnapshot.instrument_id == instrument_id,
            FundamentalSnapshot.fiscal_period.in_(QUARTER_PERIODS),
            FundamentalSnapshot.announcement_date.is_not(None),
            FundamentalSnapshot.announcement_date <= list_date,
        )
        .order_by(FundamentalSnapshot.announcement_date, FundamentalSnapshot.period_end)
    ).all()
    if not rows:
        return {"status": "missing"}
    # A later row of a period end replaces it, as in latest_quarter.
    latest = max(rows, key=lambda row: (row.period_end, row.announcement_date))
    quarter = latest_quarter(
        [
            (row.announcement_date, row.period_end, row.eps)
            for row in rows
            if row.eps is not None
        ],
        list_date,
    )
    if quarter is not None and quarter.period_end != latest.period_end:
        quarter = None

    def two(value: float | None) -> float | None:
        return None if value is None else round(value, 2)

    return {
        "period_end": latest.period_end.isoformat(),
        "fiscal_period": latest.fiscal_period,
        "eps": two(quarter.eps) if quarter else None,
        "eps_prior_year": two(quarter.year_before) if quarter else None,
        "eps_ytd": two(latest.eps),
        "roe": latest.roe,
        "announced": latest.announcement_date.isoformat(),
        "source": latest.source,
    }


def chips_20d_object(
    db: Session, instrument_id: int, list_date: date
) -> dict[str, Any]:
    """The institutions' net lots summed over the last CHIP_DAYS_HOLD chip days."""

    rows = db.scalars(
        select(ChipSnapshot)
        .where(
            ChipSnapshot.instrument_id == instrument_id,
            ChipSnapshot.trading_date <= list_date,
        )
        .order_by(desc(ChipSnapshot.trading_date))
        .limit(CHIP_DAYS_HOLD)
    ).all()
    if not rows:
        return {"status": "missing"}

    def lots(name: str) -> int | None:
        values = [getattr(row, name) for row in rows if getattr(row, name) is not None]
        return round(sum(values) / SHARES_PER_LOT) if values else None

    parts = {
        "foreign_net_lots_20d": lots("foreign_buy"),
        "trust_net_lots_20d": lots("trust_buy"),
        "dealer_net_lots_20d": lots("dealer_buy"),
    }
    known = [value for value in parts.values() if value is not None]
    return {
        "as_of": rows[0].trading_date.isoformat(),
        "days": len(rows),
        **parts,
        "institutional_net_lots_20d": sum(known) if known else None,
        "source": rows[0].source,
    }


def _mainstream(db: Session, list_date: date) -> tuple[dict[str, Any], dict[int, int]]:
    from app.mainstream import MAINSTREAM_VERSION

    run = db.scalar(
        select(MainstreamRun)
        .where(
            MainstreamRun.trading_date == list_date,
            MainstreamRun.version == MAINSTREAM_VERSION,
        )
        .order_by(desc(MainstreamRun.id))
        .limit(1)
    )
    if run is None:
        return {"status": "no_list", "version": MAINSTREAM_VERSION}, {}
    ranks = {
        row.instrument_id: row.rank
        for row in db.scalars(
            select(MainstreamItem).where(MainstreamItem.mainstream_run_id == run.id)
        )
    }
    return {
        "status": "available",
        "version": MAINSTREAM_VERSION,
        "date": run.trading_date.isoformat(),
        "count": len(ranks),
    }, ranks


def _strategy_list(
    db: Session, list_date: date, strategy: str
) -> tuple[dict[str, Any], dict[int, int]]:
    run = db.scalar(
        select(StrategyListRun)
        .where(
            StrategyListRun.strategy == strategy,
            StrategyListRun.version == LIST_VERSIONS[strategy],
            StrategyListRun.trading_date == list_date,
        )
        .order_by(desc(StrategyListRun.id))
        .limit(1)
    )
    if run is None:
        return {"status": "no_list", "version": LIST_VERSIONS[strategy]}, {}
    ranks = {
        row.instrument_id: row.rank
        for row in db.scalars(
            select(StrategyListItem).where(StrategyListItem.run_id == run.id)
        )
    }
    return {
        "status": "available",
        "version": run.version,
        "date": run.trading_date.isoformat(),
        "count": len(ranks),
    }, ranks


def _theme_heat(
    db: Session, list_date: date
) -> tuple[dict[str, Any], dict[str, ThemeHeatScore]]:
    from app.theme_heat import THEME_HEAT_VERSION

    run = db.scalar(
        select(ThemeHeatRun).where(
            ThemeHeatRun.trading_date == list_date,
            ThemeHeatRun.version == THEME_HEAT_VERSION,
        )
    )
    if run is None:
        return {"status": "no_heat_run", "version": THEME_HEAT_VERSION}, {}
    scores = {
        row.group_id: row
        for row in db.scalars(
            select(ThemeHeatScore).where(
                ThemeHeatScore.run_id == run.id, ThemeHeatScore.rank.is_not(None)
            )
        )
    }
    return {
        "status": "available",
        "version": THEME_HEAT_VERSION,
        "date": run.trading_date.isoformat(),
        "ranked": len(scores),
    }, scores


def add_hold_inputs(db: Session, snapshot: Snapshot, list_date: date) -> None:
    """Each candidate's hold inputs, ``hold_lists`` and ``input_gaps`` (#1230)."""

    payload = snapshot.payload
    by_symbol = {meta.symbol: meta.instrument_id for meta in snapshot.stocks}
    mainstream, mainstream_ranks = _mainstream(db, list_date)
    lists: dict[str, dict[str, Any]] = {"mainstream": mainstream}
    list_ranks = {"mainstream": mainstream_ranks}
    for strategy in LIST_STRATEGIES:
        lists[strategy], list_ranks[strategy] = _strategy_list(db, list_date, strategy)
    lists["theme_heat"], heat = _theme_heat(db, list_date)
    for item in payload["candidates"]:
        instrument_id = by_symbol[item["symbol"]]
        item["revenue"] = revenue_object(db, instrument_id, list_date)
        item["fundamental"] = fundamental_object(db, instrument_id, list_date)
        item["ranks"] = {
            key: list_ranks[key].get(instrument_id)
            if lists[key]["status"] == "available"
            else None
            for key in ("mainstream", *LIST_STRATEGIES)
        }
        item["chips_20d"] = chips_20d_object(db, instrument_id, list_date)
        themes = [
            {
                "group_id": group["group_id"],
                "rank": heat[group["group_id"]].rank,
                "heat": None
                if heat[group["group_id"]].heat is None
                else round(heat[group["group_id"]].heat, 4),
            }
            for group in item.get("groups") or []
            if group["group_id"] in heat
        ]
        item["theme_heat"] = sorted(themes, key=lambda theme: theme["rank"])
    payload["hold_lists"] = lists
    gaps = [dict(gap) for gap in NOT_GIVEN]
    if not any(
        (item["fundamental"].get("roe") is not None) for item in payload["candidates"]
    ):
        # The production rows have no ROE at all (2026-12-03: 29,008 rows, 0 with
        # one): said once, not per stock.
        gaps.append({"item": "roe", "text": "季度 ROE：候選池各檔都無資料"})
    for key, value in lists.items():
        if value["status"] != "available":
            gaps.append(
                {
                    "item": key,
                    "text": f"{HOLD_LIST_TEXT[key]}：名單日 {list_date.isoformat()} 無資料",
                }
            )
    payload["input_gaps"] = gaps


def build(
    db: Session,
    session_date: date,
    list_date: date,
    assembled_at: datetime,
    fact_version: str = FACT_VERSION,
    hold_inputs: bool = False,
) -> Snapshot:
    """``premarket_input.build`` with each candidate's ``level_facts`` of
    FACT_VERSION, and the hold list's inputs when HOLD_INPUTS."""

    snapshot = premarket_input.build(db, session_date, list_date, assembled_at)
    by_symbol = {meta.symbol: meta.instrument_id for meta in snapshot.stocks}
    for item in snapshot.payload["candidates"]:
        instrument = db.get(Instrument, by_symbol[item["symbol"]])
        item["level_facts"] = level_facts(
            db, instrument, list_date, session_date, fact_version
        )
    snapshot.payload["level_facts_version"] = fact_version
    if hold_inputs:
        add_hold_inputs(db, snapshot, list_date)
    return snapshot


# --- the challengers' inputs (#1619) ---------------------------------------------
# Each table's rows by exchange (the instrument's): the source the collect writes
# (worker.valuation_backfill.SOURCES, worker.sbl_daytrade_backfill.FEEDS; a test
# keeps them equal).
ACTIVITY_SOURCES = {
    "valuation": {"TWSE": "twse_bwibbu_d", "TPEx": "tpex_pe_qry_date"},
    "securities_lending": {"TWSE": "twse_twt93u", "TPEx": "tpex_sbl"},
    "day_trade": {"TWSE": "twse_twtb4u", "TPEx": "tpex_intraday_stat"},
}
ACTIVITY_TEXT = {
    "valuation": "本益比、淨值比、殖利率",
    "securities_lending": "借券賣出",
    "day_trade": "當沖",
}
EXCHANGE_TEXT = {"TWSE": "上市", "TPEx": "上櫃"}
# The NOT_GIVEN items the three tables answer (hold: valuation and securities
# lending; short: securities lending and day trading).
ACTIVITY_GAP_ITEMS = {"valuation", "securities_lending", "day_trading"}


def _activity_model(table: str):
    from app.models import DayTradeDaily, SecuritiesLendingDaily, ValuationDaily

    return {
        "valuation": ValuationDaily,
        "securities_lending": SecuritiesLendingDaily,
        "day_trade": DayTradeDaily,
    }[table]


def _activity_day(
    db: Session, model, source: str, list_date: date, cutoff_at: datetime
) -> date | None:
    """The latest session of SOURCE in MODEL on or before LIST_DATE whose rows were
    captured by CUTOFF_AT (UTC-naive): what the run could read at 08:15."""

    return db.scalar(
        select(func.max(model.trading_date)).where(
            model.source == source,
            model.trading_date <= list_date,
            model.collected_at <= cutoff_at,
        )
    )


def _shares_ratio(part: int | None, whole: int | None) -> float | None:
    if part is None or not whole:
        return None
    return round(part / whole * 100, 1)


def _activity_object(
    db: Session, table: str, row, instrument_id: int
) -> dict[str, Any]:
    day = row.trading_date
    if table == "valuation":
        return {
            "date": day.isoformat(),
            "pe_ratio": row.pe_ratio,
            "pb_ratio": row.pb_ratio,
            "dividend_yield_pct": row.dividend_yield,
            "report_period": row.report_period,
            "source": row.source,
        }
    volume = db.scalar(
        select(MarketBar.volume).where(
            MarketBar.instrument_id == instrument_id, MarketBar.trading_date == day
        )
    )
    if table == "securities_lending":
        return {
            "date": day.isoformat(),
            "sbl_sell_shares": row.sbl_sell_shares,
            "sbl_return_shares": row.sbl_return_shares,
            "sbl_balance_shares": row.sbl_balance_shares,
            "sbl_sell_pct_of_volume": _shares_ratio(row.sbl_sell_shares, volume),
            "note": row.note,
            "source": row.source,
        }
    return {
        "date": day.isoformat(),
        "day_trade_shares": row.day_trade_shares,
        "day_trade_pct_of_volume": _shares_ratio(row.day_trade_shares, volume),
        "day_trade_buy_value": row.day_trade_buy_value,
        "day_trade_sell_value": row.day_trade_sell_value,
        "sell_first_suspended": row.sell_first_suspended,
        "source": row.source,
    }


def with_activity(db: Session, snapshot: Snapshot) -> Snapshot:
    """A copy of SNAPSHOT (the champion's input, not changed) with the challengers'
    inputs (#1619): each candidate's ``valuation``, ``securities_lending`` and
    ``day_trade`` of the latest session of its exchange's rows on or before the list
    date T captured by the cutoff (D 08:15), ``activity_lists`` of those sessions,
    and ``input_gaps`` without the items they answer, plus one for each table and
    exchange without rows of T.  A stock its exchange's session has no row of is
    ``{"status": "not_listed", "date": …}`` (no 0 is filled in); an exchange
    without any session ``{"status": "missing"}``; a row a later refetch rewrote
    after the cutoff ``{"status": "not_by_cutoff", …}``."""

    payload = copy.deepcopy(snapshot.payload)
    list_date = snapshot.list_date
    exchanges = {
        meta.symbol: (
            meta.instrument_id,
            db.get(Instrument, meta.instrument_id).exchange,
        )
        for meta in snapshot.stocks
    }
    lists: dict[str, dict[str, Any]] = {}
    gaps = [
        gap
        for gap in payload.get("input_gaps", [])
        if gap.get("item") not in ACTIVITY_GAP_ITEMS
    ]
    for table, sources_of in ACTIVITY_SOURCES.items():
        model = _activity_model(table)
        days = {
            exchange: _activity_day(db, model, source, list_date, snapshot.cutoff_at)
            for exchange, source in sources_of.items()
        }
        lists[table] = {
            exchange: {
                "status": "available" if day is not None else "missing",
                "date": day.isoformat() if day is not None else None,
                "source": sources_of[exchange],
            }
            for exchange, day in days.items()
        }
        for exchange, day in days.items():
            if day == list_date:
                continue
            where = f"{ACTIVITY_TEXT[table]}（{EXCHANGE_TEXT[exchange]}）"
            gaps.append(
                {
                    "item": table,
                    "exchange": exchange,
                    "text": f"{where}：名單日 {list_date.isoformat()} 以前無資料"
                    if day is None
                    else f"{where}：名單日 {list_date.isoformat()} 無資料，"
                    f"最新是 {day.isoformat()}",
                }
            )
        for item in payload["candidates"]:
            instrument_id, exchange = exchanges[item["symbol"]]
            day = days.get(exchange)
            if day is None:
                item[table] = {"status": "missing"}
                continue
            row = db.scalar(
                select(model).where(
                    model.instrument_id == instrument_id,
                    model.trading_date == day,
                    model.source == sources_of[exchange],
                )
            )
            if row is None:
                item[table] = {"status": "not_listed", "date": day.isoformat()}
            elif row.collected_at > snapshot.cutoff_at:
                # Rewritten in place by a later refetch: its value at 08:15 is gone.
                item[table] = {"status": "not_by_cutoff", "date": day.isoformat()}
            else:
                item[table] = _activity_object(db, table, row, instrument_id)
    payload["activity_lists"] = lists
    payload["input_gaps"] = gaps
    return Snapshot(
        session_date=snapshot.session_date,
        list_date=snapshot.list_date,
        cutoff_at=snapshot.cutoff_at,
        pool_phase=snapshot.pool_phase,
        payload=payload,
        stocks=list(snapshot.stocks),
        news_ids=set(snapshot.news_ids),
    )


# --- the second challengers' inputs (#1741) ---------------------------------------
# The champion's gap items the statements answer (the hold list's; the short list
# has neither).
STATEMENT_GAP_ITEMS = {"quarterly_statements", "roe"}
STATEMENT_GAP_TEXT = {
    "quarterly_statements": "季報",
    "roe": "單季 ROE",
    "cash_flow": "營業活動現金流量與資本支出（年初至今）",
}
STATUS_TEXT = {
    "missing": "無資料",
    "not_by_cutoff": "截止點之後才寫入或改寫，截止點當時的值不在資料庫",
    "no_prior_quarter": "缺前一季，算不出",
    "missing_value": "缺淨利或權益，算不出",
    "equity_not_positive": "季底權益 ≤ 0，不算",
}


def _prior_quarter(period_end: date) -> date:
    """The quarter end before PERIOD_END."""

    first = period_end.replace(day=1, month=period_end.month - 2)
    return first - timedelta(days=1)


def quarter_roe(
    row: QuarterlyStatement, prior: QuarterlyStatement | None
) -> tuple[float | None, str]:
    """ROW's single-quarter return on equity in percent, not annualised, and its
    status (docs/DATA_SOURCES.md 季度 ROE): the parent's net income of the quarter
    (Q1 the year to date, else less PRIOR's) over the mean of the two quarter ends'
    parent equity.  An individual report's equity and income are already in the
    parent's columns (the writers' fallback)."""

    if prior is None:
        return None, "no_prior_quarter"
    income = row.net_income_parent_ytd
    if row.fiscal_period != "Q1":
        before = prior.net_income_parent_ytd
        income = None if income is None or before is None else income - before
    equities = (row.equity_parent, prior.equity_parent)
    if income is None or None in equities:
        return None, "missing_value"
    if min(equities) <= 0:
        return None, "equity_not_positive"
    return round(income / (sum(equities) / 2) * 100, 2), "available"


def _cash_flow_object(
    db: Session, row: QuarterlyStatement, cutoff_at: datetime
) -> dict[str, Any]:
    """ROW's year-to-date cash flow.  The statements job adds it to a stored row
    without changing the row's ``collected_at``, so its own capture is the time."""

    stored = (row.data_json or {}).get("cash_flow") or {}
    if row.cfo_ytd is None and row.capex_ytd is None:
        return {"status": "missing"}
    raw = db.get(RawPayload, stored.get("raw_payload_id") or row.raw_payload_id)
    if raw is None or raw.collected_at > cutoff_at:
        return {"status": "not_by_cutoff"}
    return {
        "ytd_months": row.period_end.month,
        "cfo_ytd_thousand_ntd": row.cfo_ytd,
        "capex_ytd_thousand_ntd": row.capex_ytd,
        "source": stored.get("source") or row.source,
    }


def statement_object(
    db: Session, instrument_id: int, list_date: date, cutoff_at: datetime
) -> dict[str, Any]:
    """The latest quarter whose first-seen release date is on or before LIST_DATE.

    A row is updated in place, so one written after CUTOFF_AT no longer has what
    could be read then: ``not_by_cutoff``, never an older quarter in its stead."""

    rows = db.scalars(
        select(QuarterlyStatement)
        .where(
            QuarterlyStatement.instrument_id == instrument_id,
            QuarterlyStatement.fiscal_period.in_(QUARTER_PERIODS),
            QuarterlyStatement.announcement_date <= list_date,
        )
        .order_by(desc(QuarterlyStatement.period_end))
        .limit(2)
    ).all()
    if not rows:
        return {"status": "missing"}
    row = rows[0]
    quarter = f"{row.period_end.year}{row.fiscal_period}"
    if row.collected_at > cutoff_at:
        return {"status": "not_by_cutoff", "quarter": quarter}
    prior = next(
        (
            item
            for item in rows[1:]
            if item.period_end == _prior_quarter(row.period_end)
        ),
        None,
    )
    if prior is not None and prior.collected_at > cutoff_at:
        roe, roe_status = None, "not_by_cutoff"
    else:
        roe, roe_status = quarter_roe(row, prior)
    return {
        "quarter": quarter,
        "period_end": row.period_end.isoformat(),
        "available_date": row.announcement_date.isoformat(),
        "roe_quarter_pct": roe,
        "roe_status": roe_status,
        "cash_flow": _cash_flow_object(db, row, cutoff_at),
        "source": row.source,
    }


def _statement_gaps(
    candidates: list[dict[str, Any]], list_date: date, pool: str
) -> list[dict[str, Any]]:
    """One gap for each item and reason, with the stocks of POOL it is about."""

    lacking: dict[tuple[str, str], list[str]] = {}
    for item in candidates:
        facts = item["quarterly_statement"]
        status = facts.get("status")
        if status is not None:  # no quarter: neither its ROE nor its cash flow
            reasons = dict.fromkeys(STATEMENT_GAP_TEXT, status)
        else:
            reasons = {
                "roe": facts["roe_status"],
                "cash_flow": facts["cash_flow"].get("status", "available"),
            }
        for name, reason in reasons.items():
            if reason != "available":
                lacking.setdefault((name, reason), []).append(item["symbol"])
    return [
        {
            "item": name,
            "reason": reason,
            "symbols": lacking[(name, reason)],
            "text": f"{STATEMENT_GAP_TEXT[name]}：名單日 {list_date.isoformat()} "
            + (
                f"{pool}各檔都"
                if len(lacking[(name, reason)]) == len(candidates)
                else f"有 {len(lacking[(name, reason)])} 檔"
            )
            + STATUS_TEXT[reason],
        }
        for name in STATEMENT_GAP_TEXT
        for reason in STATUS_TEXT
        if (name, reason) in lacking
    ]


def with_statements(db: Session, snapshot: Snapshot, pool: str = "候選池") -> Snapshot:
    """A copy of SNAPSHOT (a challenger's ``with_activity`` input, not changed) with
    each candidate's ``quarterly_statement`` (#1741): the latest quarter available
    on the list date with its single-quarter ROE and year-to-date cash flow,
    ``statement_quarters`` (how many stocks read each quarter), and ``input_gaps``
    naming the stocks without one instead of the champion's not-given items (POOL is
    what their text calls the candidates)."""

    payload = copy.deepcopy(snapshot.payload)
    by_symbol = {meta.symbol: meta.instrument_id for meta in snapshot.stocks}
    quarters: Counter[str] = Counter()
    for item in payload["candidates"]:
        facts = statement_object(
            db, by_symbol[item["symbol"]], snapshot.list_date, snapshot.cutoff_at
        )
        item["quarterly_statement"] = facts
        if "status" not in facts:
            quarters[facts["quarter"]] += 1
    payload["statement_quarters"] = dict(sorted(quarters.items(), reverse=True))
    payload["input_gaps"] = [
        gap
        for gap in payload.get("input_gaps", [])
        if gap.get("item") not in STATEMENT_GAP_ITEMS
    ] + _statement_gaps(payload["candidates"], snapshot.list_date, pool)
    return replace(
        snapshot,
        payload=payload,
        stocks=list(snapshot.stocks),
        news_ids=set(snapshot.news_ids),
    )


# --- the third challengers' inputs (#1792) ----------------------------------------
# The raw and the adjusted move differ by this many percentage points or more: a
# dividend or a split in between, and both are given.  FinMind's adjusted closes have
# two decimals, which alone moves them by up to about 0.15.
ADR_ADJUSTED_DIFF = 0.5
ADR_STATUS_TEXT = {
    "missing": "名單日收盤後沒有任何美股交易日的資料：還沒到或美股休市",
    "no_base": "缺名單日以前的收盤，算不出漲跌幅",
    "not_by_cutoff": "截止點之後才改寫，截止點當時的值不在資料庫",
}
# A row left out (#1888); DAYS are the US dates.
ADR_REJECTED_TEXT = {
    "base_rejected": "基準那天（美股 {days}）來源的價格有誤、沒有收，算不出漲跌幅",
    "latest_rejected": "名單日收盤後的美股交易日（{days}）來源的價格有誤、沒有收，"
    "沒有可用的收盤",
    "expected_rejected": "美股 {days} 來源的價格有誤、沒有收，只給到 `us_date` 那天",
}


def _move_pct(now: float, then: float) -> float:
    return round((now / then - 1) * 100, 2)


def adr_object(
    db: Session,
    adr: Adr,
    price: dict[str, Any],
    list_date: date,
    session_date: date,
    cutoff_at: datetime,
) -> dict[str, Any]:
    """ADR's move from the last US close before LIST_DATE to the latest session seen by
    CUTOFF_AT, in percent (#1792 decision 7974102230): one session on a usual day,
    several after a closure.  The base is early in the Taipei morning of LIST_DATE,
    before Taiwan opens, so the move covers Taiwan's session of LIST_DATE too and
    overlaps ``tw_change_pct``; it is not only what came after the Taiwan close.
    PRICE is the stock's own ``price`` object of LIST_DATE.

    A US session whose row was left out (#1888) is never skipped over: as the base
    there is no move (``base_rejected``), after LIST_DATE it is named in
    ``rejected_us_dates`` and counted in ``us_sessions``."""

    expected = expected_session(session_date)
    head = {"symbol": adr.symbol, "expected_us_date": expected.isoformat()}
    rows = db.scalars(
        select(UsAdrDaily)
        .where(
            UsAdrDaily.symbol == adr.symbol,
            UsAdrDaily.trading_date >= expected - timedelta(days=WINDOW_DAYS),
            UsAdrDaily.trading_date <= expected,
            UsAdrDaily.first_seen_at <= cutoff_at,
        )
        .order_by(UsAdrDaily.trading_date)
    ).all()
    after = [row for row in rows if row.trading_date >= list_date]
    before = [row for row in rows if row.trading_date < list_date]
    rejected = rejected_days(
        db, adr, cutoff_at, expected - timedelta(days=WINDOW_DAYS), expected
    )
    left_out = sorted(rejected - {row.trading_date for row in rows})
    later = [day for day in left_out if day >= list_date]
    if not after:
        if later:
            return {
                **head,
                "status": "latest_rejected",
                "rejected_us_dates": [day.isoformat() for day in later],
            }
        return {**head, "status": "missing"}
    missed = [
        day
        for day in left_out
        if day < list_date and (not before or day > before[-1].trading_date)
    ]
    if missed:
        return {
            **head,
            "status": "base_rejected",
            "rejected_us_dates": [day.isoformat() for day in missed],
        }
    if not before:
        return {**head, "status": "no_base"}
    latest, base = after[-1], before[-1]
    if max(latest.collected_at, base.collected_at) > cutoff_at:
        return {**head, "status": "not_by_cutoff"}
    change = _move_pct(latest.close, base.close)
    adjusted = _move_pct(latest.adj_close, base.adj_close)
    own = price.get("change_pct_1d")
    out = {
        **head,
        "us_date": latest.trading_date.isoformat(),
        "close_usd": latest.close,
        "base_us_date": base.trading_date.isoformat(),
        "us_sessions": len(after) + sum(day < latest.trading_date for day in later),
        "change_pct": change,
        "change_basis": "raw_close",
        "tw_date": list_date.isoformat(),
        "tw_change_pct": None if own is None else round(own * 100, 2),
        "tw_change_basis": PRICE_BASIS,
        "source": latest.source,
    }
    if later:
        out["rejected_us_dates"] = [day.isoformat() for day in later]
    if rejected & {latest.trading_date, base.trading_date}:
        # A stored value kept over a later bad row: its adj_close is of an older
        # answer than the other's.
        out["adjusted_change_status"] = "not_comparable"
    elif round(abs(adjusted - change), 2) >= ADR_ADJUSTED_DIFF:
        out["adjusted_change_pct"] = adjusted
    return out


def with_adr(db: Session, snapshot: Snapshot) -> Snapshot:
    """A copy of SNAPSHOT (a challenger's ``with_statements`` input, not changed) with
    ``adr`` (``adr_object``) on the candidates that have one, and ``input_gaps`` naming
    those without data or without the expected US session instead of the champion's
    not-collected item."""

    payload = copy.deepcopy(snapshot.payload)
    lacking: dict[str, list[str]] = {}
    rejected: dict[str, set[str]] = {}
    for item in payload["candidates"]:
        adr = ADR_BY_STOCK.get((item.get("exchange"), item["symbol"]))
        if adr is None:
            continue
        facts = adr_object(
            db,
            adr,
            item.get("price") or {},
            snapshot.list_date,
            snapshot.session_date,
            snapshot.cutoff_at,
        )
        item["adr"] = facts
        if "status" in facts:
            reason = facts["status"]
        elif facts["us_date"] >= facts["expected_us_date"]:
            continue
        elif facts["expected_us_date"] in facts.get("rejected_us_dates", ()):
            reason = "expected_rejected"
        else:
            reason = "expected_missing"
        lacking.setdefault(reason, []).append(item["symbol"])
        rejected.setdefault(reason, set()).update(facts.get("rejected_us_dates", ()))
    expected = expected_session(snapshot.session_date).isoformat()
    texts = {
        **ADR_STATUS_TEXT,
        "expected_missing": f"沒有美股 {expected} 的資料（還沒到或美股休市），"
        "只給到 `us_date` 那天",
        **{
            reason: text.format(days="、".join(sorted(rejected.get(reason, ()))))
            for reason, text in ADR_REJECTED_TEXT.items()
        },
    }
    payload["input_gaps"] = [
        gap for gap in payload.get("input_gaps", []) if gap.get("item") != "adr"
    ] + [
        {
            "item": "adr",
            "reason": reason,
            "symbols": lacking[reason],
            "text": f"個股 ADR：有 {len(lacking[reason])} 檔{text}",
        }
        for reason, text in texts.items()
        if reason in lacking
    ]
    return replace(
        snapshot,
        payload=payload,
        stocks=list(snapshot.stocks),
        news_ids=set(snapshot.news_ids),
    )


def adr_no_call(snapshot: Snapshot) -> str | None:
    """Why a ``with_adr`` SNAPSHOT is not worth a call, or None: without one usable
    ADR the input is v3's, and the two would differ by chance only."""

    adrs = [item["adr"] for item in snapshot.payload["candidates"] if "adr" in item]
    if not adrs:
        return "no_adr_candidate"
    return "no_adr_data" if all("status" in facts for facts in adrs) else None


def facts_value(
    item: dict[str, Any], field: str, fields: tuple[str, ...] = FACT_PRICE_FIELDS
) -> float | None:
    """The number of a price field FIELD of a candidate ITEM, or None.

    FIELD is one of PRICE_FIELDS (the list date's bar) or FIELDS (the facts'
    price fields of the version); a fact that is ``{"price", "date"}`` gives its
    price.  ``close`` is the same in both.
    """

    if field in fields:
        value: Any = item.get("level_facts") or {}
        for key in field.split("."):
            value = value.get(key) if isinstance(value, dict) else None
        if isinstance(value, dict):
            value = value.get("price")
    elif field in PRICE_FIELDS:
        value = (item.get("price") or {}).get(field)
    else:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)
