"""Fixed fake rows for the verify-stock-lab fixture database (Issue #241).

Every value is invented or computed from the constants below; nothing is read
from the production database or fetched from a source, and no timestamp comes
from the clock, so two builds are identical.  ``tools/verify/fixture_db.py``
writes ``TABLES`` into a database migrated to the Alembic head.

Three lists keep the data honest against the schema
(``backend/tests/test_verify_fixture.py`` checks them with ``PRAGMA table_info``):

- ``TABLES``: one list of complete rows per table.  Every row carries every
  head column that is not in ``INTENTIONALLY_EMPTY``, and every such column has
  a non-null value in at least one row.
- ``INTENTIONALLY_EMPTY``: columns no row writes, with the reason.
- ``OMITTED_TABLES``: head tables with no rows here, with the reason (the ``news_list_*``
  tables and ``news_item_symbols`` are filled by ``fixture_db`` from the news rows).

``EXPECTED`` holds what each of the five main pages' APIs return for this data.

Imports app.domain, app.indicators, app.taxonomy and app.tracking, which do no
I/O; the caller puts ``backend/`` on ``sys.path``.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from app.domain import (
    CANDIDATE_NOTE_PROMPT_VERSION,
    CANDIDATE_SCORE,
    CANDIDATE_SCORE_VERSION,
    GROUP_SCORE_WEIGHTS,
    HOT_GROUP_CONFIG,
    HOT_GROUP_VERSION,
    INSTITUTIONAL_FLOW_FORMULA_VERSION,
    PLAN_TRACKING_RULES,
    PLAN_TRACKING_VERSION,
    SIGNAL_CONFIDENCE_SEMANTICS,
    STRATEGY_LEVELS_VERSION,
    RuleEvaluation,
    calculate_group_score,
)
from app.strategies import (
    REGISTRY,
    NextSessionInputs,
    StrategyInputs,
    canonical_config_snapshot,
    canonical_configs,
)
from app.strategies import levels as strategy_levels
from app.indicators import (
    FIELDS,
    INDICATOR_VERSION,
    PRICE_BASIS,
    IndicatorBar,
    compute_indicators,
)
from app.taxonomy import INDUSTRY_DISPLAY_ZH, canonical_group_id
from worker.futures_bars import near_month
from app.tracking import (
    TRACKING_WINDOW_SESSIONS,
    TrackBar,
    TrackLevels,
    settle,
    track_path,
)

# ---- calendar ----

TRADING_DATE = date(2026, 10, 16)  # a Friday; the latest session in the fixture
SESSION_COUNT = 130  # enough for MA120 and MACD on the last session
NEXT_SESSION = date(2026, 10, 19)


def _weekdays(end: date, count: int) -> list[date]:
    days, cursor = [], end
    while len(days) < count:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor -= timedelta(days=1)
    return list(reversed(days))


SESSIONS = _weekdays(TRADING_DATE, SESSION_COUNT)


def _at(day: date, hour: int, minute: int = 0) -> datetime:
    """A naive UTC instant, as every DateTime column stores it."""
    return datetime(day.year, day.month, day.day, hour, minute)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


T = TRADING_DATE
COLLECTED_AT = _at(T, 9, 30)  # 17:30 Taipei, after the official files
# News 1 only: after the candidate run's computed_at (_at(T, 10), 18:00 Taipei), so the
# pre-open check (#755) counts it.
PREOPEN_NEWS_COLLECTED_AT = _at(T, 12, 0)  # 20:00 Taipei
CREATED_AT = _at(date(2026, 1, 2), 0)

# ---- instruments ----

TWSE_DAILY_ENDPOINT = "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL"
TPEX_DAILY_ENDPOINT = (
    "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes"
)
TWSE_MI_INDEX_ENDPOINT = (
    "https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX"
    f"?date={TRADING_DATE:%Y%m%d}&type=ALLBUT0999&response=json"
)
TPEX_HIGHLIGHT_ENDPOINT = "https://www.tpex.org.tw/openapi/v1/tpex_mainborad_highlight"
TPEX_EMERGING_ISSUER_ENDPOINT = "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_R"
TWSE_MONTHLY_REVENUE_ENDPOINT = "https://openapi.twse.com.tw/v1/opendata/t187ap05_L"
OFFICIAL_INDUSTRY_SOURCE = "TWSE/TPEx official OpenAPI"

# id, exchange, symbol, name, type, etf_category, industry code, listing date
_INSTRUMENTS = (
    (1, "TWSE", "9101", "示範晶圓", "stock", None, "24", date(2001, 3, 5)),
    (2, "TWSE", "9102", "示範封測", "stock", None, "24", date(2004, 7, 1)),
    (3, "TWSE", "9103", "示範電腦", "stock", None, "25", date(1998, 9, 14)),
    (4, "TPEx", "9201", "示範矽材", "stock", None, "24", date(2012, 11, 20)),
    (5, "TPEx", "9202", "示範板卡", "stock", None, "25", date(2009, 5, 6)),
    (6, "TPEx", "9203", "示範散熱", "stock", None, "25", date(2015, 2, 16)),
    (7, "TPEx", "9204", "示範生技", "stock", None, "22", date(2018, 8, 8)),
    (8, "TWSE", "00990", "示範台灣五十", "etf", "broad_market", None, date(2020, 6, 1)),
    (9, "TWSE", "TAIEX", "發行量加權股價指數", "index", None, None, None),
    # Instrument lifecycle (Issue #212), see LIFECYCLE.
    (10, "TPEx", "9205", "示範下市", "stock", None, "22", date(2010, 4, 1)),
    (11, "TPEx", "9206", "示範轉市", "stock", None, "25", date(2011, 6, 1)),
    # The market page's other two daily K charts (Issue #552).
    (12, "TPEx", "TPEX", "櫃買指數", "index", None, None, None),
    (13, "TAIFEX", "TX", "臺股期貨近月", "futures", None, None, None),
    # The US indexes of the market page (Issue #547): FRED closes, market US.
    (14, "US", "SPX", "S&P 500", "index", None, None, None),
    (15, "US", "IXIC", "NASDAQ 綜合指數", "index", None, None, None),
    (16, "US", "DJI", "道瓊工業指數", "index", None, None, None),
    (17, "US", "SOX", "費城半導體指數", "index", None, None, None),
)
US_INDEX_SYMBOLS = ("SPX", "IXIC", "DJI", "SOX")
# symbol -> first close, daily drift, base volume in lots
PRICE_PLAN = {
    "9101": (300.0, 0.0020, 8000),
    "9102": (150.0, 0.0012, 5000),
    "9103": (80.0, 0.0018, 12000),
    "9201": (60.0, 0.0016, 3000),
    "9202": (45.0, 0.0010, 2500),
    "9203": (110.0, 0.0005, 1800),
    "9204": (90.0, -0.0004, 1200),
    "00990": (50.0, 0.0008, 20000),
    "TAIEX": (22000.0, 0.0006, 5000000),
    "9205": (30.0, -0.0010, 900),
    "9206": (70.0, 0.0009, 1500),
    # Index shares and TX contracts are not lots: the base is the count / 1000.
    "TPEX": (260.0, 0.0005, 900000),
    "TX": (22000.0, 0.0006, 100),
    # FRED publishes closes only (Issue #547); the volume base is unused.
    "SPX": (6400.0, 0.0004, 0),
    "IXIC": (21000.0, 0.0005, 0),
    "DJI": (46000.0, 0.0003, 0),
    "SOX": (6000.0, 0.0008, 0),
}
# TX accumulates from its first collect (open data has only the latest
# session, Issue #552): TX_SESSIONS sessions, in whole points.  They end at
# T - 1: the near month is often a day behind (docs/DATA_SOURCES.md), so the
# market page's TX row is ``stale`` and its name cell has a 「資料 … 非最新」
# line (#858, #861: page_checks T16's two-line row).
TX_SESSIONS = 10
# Non-stock series and their bar source (the TAIEX one marks itself as test
# data for coverage.verified_taiex_sessions; the fixture has no MI_INDEX files).
SERIES_SOURCE = {
    "TAIEX": "twse_index_fixture",
    "TPEX": "tpex_index_ohlcv",
    "TX": "taifex_daily_futures",
    **{symbol: "fred_close" for symbol in ("SPX", "IXIC", "DJI", "SOX")},
}
BREAKS_OUT = {"9101", "9103", "9201", "00990"}  # close above the 20-day high on T
WATCHLIST = {"9201"}
INSTRUMENT_IDS = {row[2]: row[0] for row in _INSTRUMENTS}
STOCKS = [row for row in _INSTRUMENTS if row[4] == "stock"]
NO_CHIPS = {"9204"}  # the no-data case: no institutional or margin rows at all

# ---- instrument lifecycle (Issue #212) ----
# The rows the collector leaves for a TPEx stock that left the official lists
# (9205) and one that moved to TWSE (9206); backend/tests/
# test_instrument_lifecycle.py rebuilds them with the worker.  Neither is in a
# current list, page or count; their history stays.
DELISTED, TRANSFERRED = "9205", "9206"
# 9206 kept trading on TPEx after the TPEx list stopped carrying it: the quote
# rows from LIST_GAP_FROM to its last bar are the rows #212 stopped dropping.
LIST_GAP_FROM = SESSIONS[-13]
# symbol: status, last bar, day the lists were observed without it, TWSE
# listing date (a transfer) or None
LIFECYCLE = {
    DELISTED: ("delisted", SESSIONS[-21], SESSIONS[-15], None),
    TRANSFERRED: ("transferred", SESSIONS[-11], SESSIONS[-10], SESSIONS[-10]),
}


def lifecycle_close_day(symbol: str) -> date:
    """The last day its memberships count: before the new listing or observation."""

    _status, _last_bar, observed, listed_elsewhere = LIFECYCLE[symbol]
    return (listed_elsewhere or observed) - timedelta(days=1)


def _instrument_rows() -> list[dict[str, Any]]:
    return [
        {
            "id": item_id,
            "market": "US" if exchange == "US" else "TW",
            "exchange": exchange,
            "symbol": symbol,
            "name": name,
            "instrument_type": kind,
            "etf_category": category,
            "industry": industry,
            "listing_date": listed,
            "is_watchlisted": symbol in WATCHLIST,
            "status": LIFECYCLE[symbol][0] if symbol in LIFECYCLE else "active",
            "created_at": CREATED_AT,
        }
        for item_id, exchange, symbol, name, kind, category, industry, listed in (
            _INSTRUMENTS
        )
    ]


# ---- bars and indicators ----


def _series(symbol: str) -> list[dict[str, Any]]:
    """Deterministic OHLCV; a breakout stock closes above its 20-day high on T."""

    p0, drift, base_volume = PRICE_PLAN[symbol]
    rows = []
    for i, day in enumerate(SESSIONS):
        trend = p0 * (1 + drift * i)
        close = round(trend + p0 * 0.012 * (((i * 37) % 13) - 6) / 6, 2)
        open_ = round(close - p0 * 0.004 * (((i * 11) % 5) - 2), 2)
        high = round(max(open_, close) + p0 * 0.006, 2)
        low = round(min(open_, close) - p0 * 0.006, 2)
        volume = int(base_volume * 1000 * (1 + ((i * 29) % 7) / 10))
        rows.append(
            {
                "day": day,
                "open": open_,
                "high": high,
                "low": low,
                "close": close,
                "volume": volume,
            }
        )
    if symbol in LIFECYCLE:
        rows = [row for row in rows if row["day"] <= LIFECYCLE[symbol][1]]
    if symbol in US_INDEX_SYMBOLS:
        # FRED closes of the US sessions before T (the collect of T asks up to
        # T - 1): no open/high/low or volume (worker.us_index_bars).
        rows = [
            {**row, "open": None, "high": None, "low": None, "volume": None}
            for row in rows
            if row["day"] < T
        ]
    if symbol == "TX":
        rows = [
            {
                **row,
                **{
                    key: float(round(row[key]))
                    for key in ("open", "high", "low", "close")
                },
            }
            for row in rows[-TX_SESSIONS - 1 : -1]
        ]
    if symbol in BREAKS_OUT:
        prior = rows[-21:-1]
        last = rows[-1]
        last["close"] = round(max(row["high"] for row in prior) * 1.02, 2)
        last["open"] = round(last["close"] * 0.99, 2)
        last["high"] = round(last["close"] * 1.004, 2)
        last["low"] = round(last["open"] * 0.996, 2)
        last["volume"] = int(sum(row["volume"] for row in prior) / 20 * 1.6)
    return rows


SERIES = {row[2]: _series(row[2]) for row in _INSTRUMENTS}
RAW_PAYLOAD_BY_EXCHANGE = {"TWSE": 1, "TPEx": 2}


def _bar_rows() -> list[dict[str, Any]]:
    rows = []
    next_id = 1
    for item_id, exchange, symbol, _name, kind, *_rest in _INSTRUMENTS:
        source = SERIES_SOURCE.get(symbol) or ("twse" if exchange == "TWSE" else "tpex")
        for bar in SERIES[symbol]:
            day = bar["day"]
            rows.append(
                {
                    "id": next_id,
                    "instrument_id": item_id,
                    "trading_date": day,
                    "open": bar["open"],
                    "high": bar["high"],
                    "low": bar["low"],
                    "close": bar["close"],
                    "adj_close": bar["close"],
                    "volume": bar["volume"],
                    # Close only (Issue #547): the #552 null rules.
                    **(
                        {
                            "turnover": 0.0,
                            "turnover_status": "unavailable",
                            "turnover_reason": "not_published",
                            "price_reason": "source_missing_ohlc",
                        }
                        if symbol in US_INDEX_SYMBOLS
                        else {
                            "turnover": round(bar["close"] * bar["volume"], 0),
                            "turnover_status": "available",
                            "turnover_reason": None,
                            "price_reason": None,
                        }
                    ),
                    "source": source,
                    "data_as_of": _at(day, 6),
                    "collected_at": _at(day, 9, 30),
                    # Only T came from the fixture's official collect run.
                    "raw_payload_id": RAW_PAYLOAD_BY_EXCHANGE[exchange]
                    if day == T and kind not in ("index", "futures")
                    else None,
                    "is_suspended": False,
                    # TX rows: the near month of each day (worker.futures_bars).
                    "contract_month": near_month(day) if kind == "futures" else None,
                    "open_interest": 80000 + bar["volume"] % 997
                    if kind == "futures"
                    else None,
                    "settlement_price": bar["close"] - 5 if kind == "futures" else None,
                }
            )
            next_id += 1
    return rows


def _indicator_rows() -> list[dict[str, Any]]:
    rows = []
    next_id = 1
    for item_id, _exchange, symbol, _name, kind, *_rest in _INSTRUMENTS:
        if kind == "index":
            continue
        points = compute_indicators(
            IndicatorBar(
                trading_date=bar["day"],
                open=bar["open"],
                high=bar["high"],
                low=bar["low"],
                close=bar["close"],
                volume=bar["volume"],
            )
            for bar in SERIES[symbol]
        )
        for point in points:
            rows.append(
                {
                    "id": next_id,
                    "instrument_id": item_id,
                    "trading_date": point.trading_date,
                    "formula_version": INDICATOR_VERSION,
                    "price_basis": PRICE_BASIS,
                    "bar_count": point.bar_count,
                    **{name: point.values.get(name) for name in FIELDS},
                    "null_reasons": point.reasons,
                    "source": "derived:market_bars",
                    "computed_at": COLLECTED_AT,
                }
            )
            next_id += 1
    return rows


# ---- chips ----

CHIP_SESSIONS = SESSIONS[-25:]
# Each value group names its own file, as collect writes it (Issue #395).
CHIP_SOURCE_BY_EXCHANGE = {"TWSE": "twse_t86", "TPEx": "tpex_3insti"}
MARGIN_SOURCE_BY_EXCHANGE = {"TWSE": "twse_margin", "TPEx": "tpex_margin"}


def _chip_rows() -> list[dict[str, Any]]:
    rows = []
    next_id = 1
    for item_id, exchange, symbol, _name, kind, *_rest in STOCKS:
        if symbol in NO_CHIPS or symbol in LIFECYCLE:
            continue
        for i, day in enumerate(CHIP_SESSIONS):
            wobble = ((i * 7 + item_id) % 5) - 2
            rows.append(
                {
                    "id": next_id,
                    "instrument_id": item_id,
                    "trading_date": day,
                    "foreign_buy": float(150000 + 40000 * wobble + 10000 * item_id),
                    "trust_buy": float(30000 + 8000 * wobble),
                    "dealer_buy": float(-5000 + 2000 * wobble),
                    "margin_balance": float(2000 - 15 * i + 100 * item_id),
                    "margin_change": -15.0 if i else 0.0,
                    "short_balance": float(120 + 3 * wobble),
                    "borrowed_sell": float(40 + wobble),
                    "day_trade_ratio": round(0.18 + 0.01 * wobble, 4),
                    "source": f"{CHIP_SOURCE_BY_EXCHANGE[exchange]}"
                    f"+{MARGIN_SOURCE_BY_EXCHANGE[exchange]}",
                    "data_as_of": _at(day, 8),
                    "collected_at": _at(day, 9, 30),
                    "institutional_source": CHIP_SOURCE_BY_EXCHANGE[exchange],
                    "institutional_data_as_of": _at(day, 8),
                    "institutional_collected_at": _at(day, 9, 30),
                    "margin_source": MARGIN_SOURCE_BY_EXCHANGE[exchange],
                    "margin_data_as_of": _at(day, 8),
                    "margin_collected_at": _at(day, 9, 30),
                }
            )
            next_id += 1
    return rows


def _data_quality_rows() -> list[dict[str, Any]]:
    rows = []
    for item_id, exchange, symbol, _name, kind, *_rest in _INSTRUMENTS:
        if kind in ("index", "futures"):
            continue
        missing = (
            ["foreign_buy", "trust_buy", "dealer_buy", "institutional_flow_5d"]
            if symbol in NO_CHIPS
            else []
        )
        rows.append(
            {
                "id": item_id,
                "entity_type": "instrument",
                "entity_key": f"{exchange}:{symbol}",
                "as_of_date": T,
                "status": "partial" if missing else "complete",
                "missing_fields_json": missing,
                "checks_json": {
                    "market_bar": True,
                    "bars_60d": True,
                    "institutional_flow_5d": not missing,
                },
                "source": "official",
                "checked_at": COLLECTED_AT,
            }
        )
    for offset, (symbol, (status, _last, observed, listed)) in enumerate(
        sorted(LIFECYCLE.items())
    ):
        rows.append(
            {
                "id": 100 + offset,
                "entity_type": "instrument_status",
                "entity_key": f"TPEx:{symbol}",
                "as_of_date": observed,
                "status": status,
                "missing_fields_json": [],
                "checks_json": {
                    "previous_status": "active",
                    "status": status,
                    "reason": "listed_on_other_exchange"
                    if listed
                    else "absent_from_official_lists",
                    "close_day": lifecycle_close_day(symbol).isoformat(),
                },
                "source": "tpex",
                "checked_at": _at(observed, 10),
            }
        )
    return rows


# ---- groups ----

SEMICONDUCTOR_ID = canonical_group_id("industry", "Semiconductor")
COMPUTER_ID = canonical_group_id("industry", "Computer and Peripherals")
BIOTECH_ID = canonical_group_id("industry", "Biotechnology")
AI_SERVER_ID = "theme-demo-ai-server"
PACKAGING_ID = "theme-demo-advanced-packaging"
THEME_VERSION = "themes_v1:2026.10.01"
THEME_SOURCE = "theme_table:tools/verify/fixture_data.py"


def _industry_group(group_id: str, label: str) -> dict[str, Any]:
    return {
        "id": group_id,
        "name": f"Industry · {label}",
        "group_type": "official_industry",
        "definition_version": "official-v1",
        "source": OFFICIAL_INDUSTRY_SOURCE,
        "active": True,
        "display_name_zh": INDUSTRY_DISPLAY_ZH[label],
        "display_description_zh": "依官方共同產業分類建立的市場族群。",
        "display_category": "股票族群",
        "name_source": "TWSE/TPEx official classification",
        "name_status": "official",
    }


def _theme_group(group_id: str, name: str, description: str) -> dict[str, Any]:
    return {
        "id": group_id,
        "name": name,
        "group_type": "theme",
        "definition_version": THEME_VERSION,
        "source": THEME_SOURCE,
        "active": True,
        "display_name_zh": name,
        "display_description_zh": description,
        "display_category": "題材",
        "name_source": THEME_SOURCE,
        "name_status": "verified",
    }


GROUPS = [
    _industry_group(SEMICONDUCTOR_ID, "Semiconductor"),
    _industry_group(COMPUTER_ID, "Computer and Peripherals"),
    _industry_group(BIOTECH_ID, "Biotechnology"),
    _theme_group(
        AI_SERVER_ID, "示範 AI 伺服器", "虛構題材：AI 伺服器組裝與板卡供應鏈。"
    ),
    _theme_group(PACKAGING_ID, "示範先進封裝", "虛構題材：晶圓代工與先進封裝材料。"),
]
# group id -> (board, members in candidate order, rank on T, data quality)
GROUP_PLAN = {
    SEMICONDUCTOR_ID: ("industry", ["9101", "9201", "9102"], 1, "complete"),
    COMPUTER_ID: ("industry", ["9103", "9202", "9203"], 2, "complete"),
    # One member is below MIN_GROUP_MEMBERS: stored unscored and unranked.
    # The delisted 9205 and the moved 9206 left these groups (LIFECYCLE).
    BIOTECH_ID: ("industry", ["9204"], None, "insufficient_members"),
    AI_SERVER_ID: ("theme", ["9101", "9103", "9202"], 1, "complete"),
    PACKAGING_ID: ("theme", ["9101", "9201", "9102"], 2, "complete"),
}
SYMBOL_EXCHANGE = {row[2]: row[1] for row in _INSTRUMENTS}
MEMBERS_FROM = date(2026, 1, 2)


def _membership_source(group_id: str, symbol: str) -> str:
    board = GROUP_PLAN[group_id][0]
    if board == "industry":
        return f"{OFFICIAL_INDUSTRY_SOURCE}; exchange={SYMBOL_EXCHANGE[symbol]}"
    return (
        '{"kind":"theme_table","url":"https://example.com/demo/'
        f'{symbol}","relation":"product_line","relevance":"high",'
        f'"theme_version":"{THEME_VERSION}"}}'
    )


def _membership_rows() -> list[dict[str, Any]]:
    rows = []
    next_id = 1
    for group_id, (_board, members, _rank, _quality) in GROUP_PLAN.items():
        for symbol in sorted(members):
            rows.append(
                {
                    "id": next_id,
                    "group_id": group_id,
                    "instrument_id": INSTRUMENT_IDS[symbol],
                    "role": "member",
                    "confidence": 1.0,
                    "valid_from": MEMBERS_FROM,
                    "valid_to": None,
                    "source": _membership_source(group_id, symbol),
                }
            )
            next_id += 1
    for symbol, group_id in ((DELISTED, BIOTECH_ID), (TRANSFERRED, COMPUTER_ID)):
        rows.append(
            {
                "id": next_id,
                "group_id": group_id,
                "instrument_id": INSTRUMENT_IDS[symbol],
                "role": "member",
                "confidence": 1.0,
                "valid_from": MEMBERS_FROM,
                "valid_to": lifecycle_close_day(symbol),
                "source": f"{OFFICIAL_INDUSTRY_SOURCE}; exchange=TPEx",
            }
        )
        next_id += 1
    return rows


SCORE_SESSIONS = SESSIONS[-5:]


def _score_rows() -> list[dict[str, Any]]:
    rows = []
    next_id = 1
    for offset, day in enumerate(SCORE_SESSIONS):
        for group_id, (board, members, rank, quality) in GROUP_PLAN.items():
            lead = rank == 1
            ranked = rank is not None
            step = offset - (len(SCORE_SESSIONS) - 1)  # 0 on T
            relative = {
                "1d": round((0.012 if lead else 0.004) + 0.001 * step, 6),
                "5d": round((0.035 if lead else 0.015) + 0.002 * step, 6),
                "20d": round((0.080 if lead else 0.030) + 0.003 * step, 6),
            }
            flow_complete = not any(symbol in NO_CHIPS for symbol in members)
            normalized = {
                "relative_return": 1.0 if lead else 0.0,
                "breadth": round((0.9 if lead else 0.6) + 0.01 * step, 6),
                "volume_strength": 1.0 if lead else 0.0,
                "institutional_flow": (1.0 if lead else 0.0) if flow_complete else None,
                "catalyst": round((0.6 if lead else 0.3) + 0.02 * step, 6),
            }
            score = calculate_group_score(normalized) if ranked else None
            candidates = (
                [
                    {
                        "instrument_id": INSTRUMENT_IDS[symbol],
                        "exchange": SYMBOL_EXCHANGE[symbol],
                        "symbol": symbol,
                    }
                    for symbol in members
                ]
                if ranked
                else []
            )
            # Per-member excess returns spread around the group's (#280 member table).
            member_returns = [
                {
                    "instrument_id": INSTRUMENT_IDS[symbol],
                    "exchange": SYMBOL_EXCHANGE[symbol],
                    "symbol": symbol,
                    "excess_return_5d": round(relative["5d"] + 0.01 * (1 - index), 6),
                    "excess_return_20d": round(relative["20d"] + 0.02 * (1 - index), 6),
                }
                for index, symbol in enumerate(members)
                if ranked
            ]
            rows.append(
                {
                    "id": next_id,
                    "group_id": group_id,
                    "trading_date": day,
                    "relative_return": relative["20d"],
                    "relative_return_1d": relative["1d"],
                    "relative_return_5d": relative["5d"],
                    "relative_return_20d": relative["20d"],
                    "breadth": normalized["breadth"],
                    "volume_strength": normalized["volume_strength"],
                    "institutional_flow": normalized["institutional_flow"],
                    "catalyst": normalized["catalyst"],
                    "score": score,
                    "rank": rank,
                    "eligible_members": len(members),
                    "data_quality": quality,
                    "details_json": {
                        "hot_group_version": HOT_GROUP_VERSION,
                        "benchmark": "TAIEX",
                        "benchmark_returns": {"1d": 0.004, "5d": 0.011, "20d": 0.025},
                        "candidate_identity_version": "instrument-id-v1",
                        "candidate_instruments": candidates,
                        "candidate_symbols": [item["symbol"] for item in candidates],
                        "member_return_identity_version": "instrument-id-v1",
                        "member_returns": member_returns,
                        "minimum_candidate_policy": [2, 4],
                        "normalized_values": normalized,
                        "institutional_flow_coverage": {
                            "available": sum(
                                symbol not in NO_CHIPS for symbol in members
                            ),
                            "eligible": len(members),
                            "member_count": len(members),
                            "complete": flow_complete,
                        },
                        "leaderboard": "equity",
                        "board": board,
                        "member_count": len(members),
                        "weights": GROUP_SCORE_WEIGHTS,
                        "methodology": HOT_GROUP_CONFIG["components"],
                    },
                }
            )
            next_id += 1
    return rows


# ---- strategies and signals ----

STRATEGY_IDS = {"breakout_v3": 1, "pullback_v4": 2, "hot_group_v1": 3}


def _strategy_rows() -> list[dict[str, Any]]:
    snapshots = canonical_config_snapshot()
    return [
        {
            "id": STRATEGY_IDS[key],
            "name": config["name"],
            "version": config["version"],
            "formula_version": INSTITUTIONAL_FLOW_FORMULA_VERSION,
            "kind": config["kind"],
            "config_json": snapshots[key],
            "canonical_config_snapshot": snapshots[key],
            "active": True,
            "created_at": CREATED_AT,
        }
        for key, config in canonical_configs().items()
    ]


# symbol -> (breakout status, pullback status); the ETF's conditional breakout
# is excluded from the candidate pool (stock and ipo only).
SIGNAL_PLAN = {
    "9101": ("conditional", "observation"),
    "9102": ("observation", "observation"),
    "9103": ("conditional", "observation"),
    "9201": ("conditional", "observation"),
    "9202": ("observation", "observation"),
    "9203": ("observation", "observation"),
    "9204": ("data_incomplete", "data_incomplete"),
    "00990": ("conditional", "observation"),
}
GROUP_OF = {
    "9101": SEMICONDUCTOR_ID,
    "9102": SEMICONDUCTOR_ID,
    "9201": SEMICONDUCTOR_ID,
}


def _signal_rows() -> list[dict[str, Any]]:
    rows = []
    next_id = 1
    for symbol, statuses in SIGNAL_PLAN.items():
        item_id = INSTRUMENT_IDS[symbol]
        exchange = SYMBOL_EXCHANGE[symbol]
        bars = SERIES[symbol]
        prior = bars[-21:-1]
        close = bars[-1]["close"]
        closes = [bar["close"] for bar in bars]
        ma20 = round(sum(closes[-20:]) / 20, 4)
        ma60 = round(sum(closes[-60:]) / 60, 4)
        for strategy, status in zip(("breakout_v3", "pullback_v4"), statuses):
            breakout = strategy == "breakout_v3"
            conditional = status == "conditional"
            entry = close
            invalid = round(entry * 0.95, 2) if conditional else None
            target_1 = (
                round(entry + 1.6 * (entry - invalid), 2) if conditional else None
            )
            target_2 = (
                round(entry + 2.4 * (entry - invalid), 2) if conditional else None
            )
            incomplete = status == "data_incomplete"
            rows.append(
                {
                    "id": next_id,
                    "signal_key": f"analysis-{exchange}-{symbol}-{T.isoformat()}-{strategy}-1.0.0",
                    "signal_date": T,
                    "instrument_id": item_id,
                    "strategy_version_id": STRATEGY_IDS[strategy],
                    "status": status,
                    "entry_type": "breakout" if breakout else "pullback",
                    "breakout_price": entry if conditional else None,
                    "reference_entry": None,
                    "pullback_low": None,
                    "pullback_high": None,
                    "invalid_price": invalid,
                    "target_1": target_1,
                    "target_2": target_2,
                    "rationale": (
                        f"breakout={'passed' if conditional else 'not_triggered'}; "
                        f"pullback=not_triggered; "
                        + (
                            "missing=institutional_flow_to_turnover_ratio_5d"
                            if incomplete
                            else "required inputs complete"
                        )
                    ),
                    "data_cutoff": f"{T.isoformat()} 13:30 Asia/Taipei",
                    "source_report": "twse" if exchange == "TWSE" else "tpex",
                    "earliest_execution_date": NEXT_SESSION,
                    "data_quality": "incomplete" if incomplete else "complete",
                    "rule_evidence_json": {
                        "strategy": strategy,
                        "strategy_version": "1.0.0",
                        "confidence_semantics": SIGNAL_CONFIDENCE_SEMANTICS,
                        "actionable": conditional,
                        "breakout": {
                            "state": "passed"
                            if breakout and conditional
                            else "not_triggered",
                            "reasons": [],
                        },
                        "pullback": {"state": "not_triggered", "reasons": []},
                        "inputs": {
                            "prior_20_highs": [bar["high"] for bar in prior],
                            "prior_20_volumes": [bar["volume"] for bar in prior],
                            "group_excess_return_20d": 0.08
                            if symbol in GROUP_OF
                            else 0.03,
                            "institutional_flow_to_turnover_ratio_5d": None
                            if incomplete
                            else 0.12,
                            "strategy_institutional_flow_to_average_volume_ratio_5d": None
                            if incomplete
                            else 0.12,
                            "institutional_flow_ratio_denominator": "average_daily_volume_20d",
                            "institutional_flow_formula_version": INSTITUTIONAL_FLOW_FORMULA_VERSION,
                            "margin_balance_change_ratio_5d": None
                            if incomplete
                            else -0.03,
                            "bar_count_60d": 60,
                            "ma20": ma20,
                            "ma60": ma60,
                        },
                        "risk_validation": {"valid": True, "errors": []},
                        "execution": {
                            "signal_time": "T_close",
                            "earliest": NEXT_SESSION.isoformat(),
                            "fill_policy": "next_session_open_or_better_plus_adverse_slippage",
                        },
                    },
                    "created_at": COLLECTED_AT,
                }
            )
            next_id += 1
    return rows


def _strategy_level_rows() -> list[dict[str, Any]]:
    """strategy_levels of every signal (#274), computed by the strategies' own
    formulas from the series: T's evaluation, the next session's close and
    volume, and the compact condition list the levels step stores."""

    rows = []
    for signal in _signal_rows():
        symbol = next(
            s for s, i in INSTRUMENT_IDS.items() if i == signal["instrument_id"]
        )
        instrument = next(row for row in _INSTRUMENTS if row[2] == symbol)
        strategy = REGISTRY[
            next(
                k for k, v in STRATEGY_IDS.items() if v == signal["strategy_version_id"]
            )
        ]
        bars = SERIES[symbol]
        evidence = signal["rule_evidence_json"]["inputs"]
        inputs = StrategyInputs(
            bar_count=evidence["bar_count_60d"],
            close=bars[-1]["close"],
            volume=bars[-1]["volume"],
            ma20=evidence["ma20"],
            ma60=evidence["ma60"],
            atr14=None,
            prior_highs=evidence["prior_20_highs"],
            prior_volumes=evidence["prior_20_volumes"],
            group_excess_return_20d=evidence["group_excess_return_20d"],
            institutional_flow_ratio_5d=evidence[
                "institutional_flow_to_turnover_ratio_5d"
            ],
            margin_change_ratio_5d=evidence["margin_balance_change_ratio_5d"],
        )
        evaluation = (
            RuleEvaluation(True, "passed")
            if signal["status"] == "conditional"
            else strategy.evaluate(inputs)
        )
        observation = strategy.observation_levels(
            NextSessionInputs(
                instrument_type=instrument[4],
                etf_category=instrument[5],
                bar_count=inputs.bar_count,
                is_suspended=False,
                close=inputs.close,
                atr14=None,
                closes=tuple(bar["close"] for bar in bars[-59:]),
                highs=tuple(bar["high"] for bar in bars[-20:]),
                volumes=tuple(bar["volume"] for bar in bars[-20:]),
                group_excess_return_20d=inputs.group_excess_return_20d,
                institutional_flow_ratio_5d=inputs.institutional_flow_ratio_5d,
                margin_change_ratio_5d=inputs.margin_change_ratio_5d,
            )
        )
        conditions = [
            *strategy_levels.common_conditions(
                instrument_type=instrument[4],
                etf_category=instrument[5],
                bar_count=inputs.bar_count,
                is_suspended=False,
                evaluation=evaluation,
            ),
            *strategy.conditions(inputs, evaluation, observation),
        ]
        rows.append(
            {
                "id": signal["id"],
                "signal_id": signal["id"],
                "levels_version": STRATEGY_LEVELS_VERSION,
                **strategy_levels.as_json(observation),
                "next_session_date": NEXT_SESSION,
                "conditions_json": strategy_levels.compact_conditions(
                    strategy, conditions
                ),
                "price_basis": strategy_levels.PRICE_BASIS_SIGNAL_DAY,
                "computed_at": COLLECTED_AT,
            }
        )
    return rows


# ---- runs and payloads ----


def _ingestion_rows() -> list[dict[str, Any]]:
    def run(
        item_id,
        run_type,
        source,
        records,
        data_as_of,
        metadata,
        start,
        *,
        run_date=T,
        status="success",
    ):
        return {
            "id": item_id,
            "run_type": run_type,
            "source": source,
            "run_date": run_date,
            "status": status,
            "records": records,
            "request_key": f"{run_type}:{source}:{run_date.isoformat()}",
            "data_as_of": data_as_of,
            "metadata_json": metadata,
            "started_at": start,
            "finished_at": start + timedelta(minutes=10),
            "updated_at": start + timedelta(minutes=10),
        }

    return [
        run(1, "collect", "official", 7, T.isoformat(), {"fixture": True}, _at(T, 9)),
        run(
            2,
            "news",
            "news",
            6,
            f"{T.isoformat()}T10:00:00+08:00",
            {"feeds": 2},
            _at(T, 2),
        ),
        run(
            3,
            "news_llm",
            "claude",
            5,
            None,
            {"prompt_version": NEWS_LLM_VERSION, "calls": 5},
            _at(T, 3),
        ),
        run(
            4,
            "candidate_notes",
            "claude",
            3,
            None,
            {"prompt_version": CANDIDATE_NOTE_PROMPT_VERSION, "calls": 3},
            _at(T, 10),
        ),
        # The next weekday was a market holiday (Issue #249): the newest official
        # collect run found no data, and the pages keep showing T.
        run(
            5,
            "collect",
            "official",
            0,
            None,
            {"fixture": True, "no_data_dates": [NEXT_SESSION.isoformat()]},
            _at(NEXT_SESSION, 13, 20),
            run_date=NEXT_SESSION,
            status="skipped",
        ),
    ]


def _raw_payload_rows() -> list[dict[str, Any]]:
    def raw(item_id, run_id, source, endpoint, data_as_of):
        digest = _sha(f"{source}|{endpoint}|{data_as_of}")
        return {
            "id": item_id,
            "ingestion_run_id": run_id,
            "source": source,
            "endpoint": endpoint,
            # Fictional location; the fixture ships no raw files.
            "payload_path": f"raw/{source}/{T:%Y/%m/%d}/{digest}.json",
            "sha256": digest,
            "data_as_of": data_as_of,
            "collected_at": COLLECTED_AT,
        }

    return [
        raw(1, 1, "twse", TWSE_DAILY_ENDPOINT, T.isoformat()),
        raw(2, 1, "tpex", TPEX_DAILY_ENDPOINT, T.isoformat()),
        raw(
            3, 2, "news:demo_finance", "https://example.com/rss/finance", T.isoformat()
        ),
        raw(4, 2, "news:demo_wire", "https://example.org/rss/markets", T.isoformat()),
        raw(
            5, 1, "mops", "https://example.net/mops/material-information", T.isoformat()
        ),
        raw(6, 1, "twse", TWSE_MI_INDEX_ENDPOINT, T.isoformat()),
        raw(7, 1, "tpex", TPEX_HIGHLIGHT_ENDPOINT, T.isoformat()),
        raw(8, 1, "tpex", TPEX_EMERGING_ISSUER_ENDPOINT, T.isoformat()),
        raw(9, 1, "twse", TWSE_MONTHLY_REVENUE_ENDPOINT, T.isoformat()),
    ]


# ---- TPEx emerging roster (names AI news candidates only, Issue #512) ----


def _emerging_issuer_rows() -> list[dict[str, Any]]:
    """One fictional 興櫃 company, named on news 2's AI candidates as 「（興櫃）」."""

    return [
        {
            "symbol": "9801",
            "name": "示範興櫃",
            "market": "emerging",
            "as_of_date": T,
            "raw_payload_id": 8,
        }
    ]


# ---- market summaries (dashboard.market_overview, Issue #275) ----


def _market_summary_rows() -> list[dict[str, Any]]:
    """Both exchanges on T with invented values; TPEx has no 無比價 count."""

    common = {"trading_date": T, "data_as_of": T.isoformat()}
    return [
        {
            "id": 1,
            "exchange": "TWSE",
            **common,
            "index_name": "發行量加權股價指數",
            "index_close": 24012.35,
            "index_change": -118.4,
            "index_change_pct": -0.0049,
            "change_pct_method": "official",
            "turnover": 412345678901,
            "turnover_scope": "twse_all_securities",
            "advancers": 312,
            "decliners": 655,
            "unchanged": 98,
            "limit_up": 4,
            "limit_down": 2,
            "unmatched": 9,
            "not_comparable": 1,
            "breadth_scope": "twse_stocks",
            "source": "twse_mi_index",
            "collected_at": COLLECTED_AT,
            "raw_payload_id": 6,
        },
        {
            "id": 2,
            "exchange": "TPEx",
            **common,
            "index_name": "櫃買指數",
            "index_close": 251.2,
            "index_change": 1.6,
            "index_change_pct": 0.00641,
            "change_pct_method": "derived",
            "turnover": 98765000000,
            "turnover_scope": "tpex_stocks",
            "advancers": 420,
            "decliners": 380,
            "unchanged": 61,
            "limit_up": 7,
            "limit_down": 1,
            "unmatched": 22,
            "not_comparable": None,
            "breadth_scope": "tpex_stocks",
            "source": "tpex_mainborad_highlight",
            "collected_at": COLLECTED_AT,
            "raw_payload_id": 7,
        },
    ]


# ---- news ----

DOMESTIC_SOURCE = "示範財經社"
INTERNATIONAL_SOURCE = "Demo Wire"
WIRE_SOURCE = "示範通訊社"


def _news(
    item_id: int,
    *,
    category: str,
    source_kind: str,
    source_name: str,
    title: str,
    summary: str,
    published_at: datetime | None,
    event_date: date | None = None,
    symbols: list[str],
    raw_payload_id: int,
    language: str = "zh-Hant",
    collected_at: datetime = COLLECTED_AT,
) -> dict[str, Any]:
    key = f"news:fixture:{item_id}"
    if published_at is not None:
        temporal = {
            "published_at": published_at,
            "event_date": None,
            "time_basis": "published",
            "time_precision": "datetime",
            "display_time": published_at,
        }
    else:
        temporal = {
            "published_at": None,
            "event_date": event_date,
            "time_basis": "event_date",
            "time_precision": "date",
            "display_time": datetime(event_date.year, event_date.month, event_date.day),
        }
    return {
        "id": item_id,
        "canonical_key": key,
        "dedupe_cluster_id": key,
        "category": category,
        "source_kind": source_kind,
        "source_name": source_name,
        "source_url": f"https://example.com/news/{item_id}",
        "source_url_kind": "item",
        "source_item_id": f"fixture-{item_id}",
        "title": title,
        "summary": summary,
        "language": language,
        **temporal,
        "time_consistency": "verified",
        "collected_at": collected_at,
        "symbols_json": symbols,
        "theme_ids_json": [],
        "impact_scope": "instrument" if symbols else "market",
        "impact_direction": "unknown",
        "impact_method": "default_unknown",
        "confidence": "unknown",
        "raw_payload_id": raw_payload_id,
        "content_hash": _sha(f"{key}|{title}|{summary}"),
        "status": "active",
    }


def _news_rows() -> list[dict[str, Any]]:
    yesterday = SESSIONS[-2]
    return [
        _news(
            1,
            category="domestic",
            source_kind="media",
            source_name=DOMESTIC_SOURCE,
            title="示範晶圓第三季營收創新高 先進製程需求續強",
            summary="虛構新聞：示範晶圓公布第三季營收，年增兩成，先進製程占比提高。",
            published_at=_at(T, 1, 30),
            symbols=["TWSE:9101"],
            raw_payload_id=3,
            # Collected by the 20:00 news run, after the list was computed (18:00 Taipei):
            # the overnight news of the 08:20 pre-open check (#755 review 6889365957).
            collected_at=PREOPEN_NEWS_COLLECTED_AT,
        ),
        _news(
            2,
            category="domestic",
            source_kind="media",
            source_name=DOMESTIC_SOURCE,
            title="伺服器需求升溫 示範電腦液冷機櫃接單轉強",
            summary="虛構新聞：示範電腦表示液冷機櫃訂單能見度延伸至明年上半年。",
            published_at=_at(yesterday, 5, 0),
            symbols=["TWSE:9103"],
            raw_payload_id=3,
        ),
        _news(
            3,
            category="domestic",
            source_kind="media",
            source_name=DOMESTIC_SOURCE,
            title="示範散熱新廠擴產進度延後一季",
            summary="虛構新聞：示範散熱新廠設備進駐時程延後，尚未產生 AI 判讀。",
            published_at=_at(yesterday, 3, 0),
            symbols=["TPEx:9203"],
            raw_payload_id=3,
        ),
        # The same wire story from a second source, with an AI direction (#613).
        _news(
            7,
            category="domestic",
            source_kind="media",
            source_name=WIRE_SOURCE,
            title="示範散熱新廠擴產進度延後一季",
            summary="虛構新聞：通訊社轉載示範散熱新廠設備進駐延後一事。",
            published_at=_at(yesterday, 2, 30),
            symbols=[],
            raw_payload_id=3,
        ),
        _news(
            4,
            category="international",
            source_kind="media",
            source_name=INTERNATIONAL_SOURCE,
            title="Demo: global chip equipment orders rise for a third month",
            summary="Fictional story: equipment makers report higher orders from foundries.",
            published_at=_at(yesterday, 13, 0),
            symbols=[],
            raw_payload_id=4,
            language="en",
        ),
        _news(
            5,
            category="international",
            source_kind="media",
            source_name=INTERNATIONAL_SOURCE,
            title="Demo: cloud provider trims next-year capex guidance",
            summary="Fictional story: a cloud provider lowers its capital spending plan.",
            published_at=_at(T, 0, 30),
            symbols=[],
            raw_payload_id=4,
            language="en",
        ),
        _news(
            6,
            category="company",
            source_kind="official_disclosure",
            source_name="MOPS",
            title="示範封測 公告董事會通過現金股利分派",
            summary="虛構公告：董事會決議每股配發現金股利 3 元。",
            published_at=None,
            event_date=T,
            symbols=["TWSE:9102"],
            raw_payload_id=5,
        ),
    ]


LLM_MODEL = "claude-sonnet-5-5"
# The news prompt version the current candidate score names (#262): news_v3,
# which also reads news_v4 (#676).
NEWS_PROMPT_VERSION = CANDIDATE_SCORE["components"]["news_sentiment"][
    "llm_prompt_version"
]
# The version worker.news_llm writes since #676; news_v3 rows stay and the API
# shows them (news 1, whose theme candidates no page shows).
NEWS_LLM_VERSION = "news_v4"


def _llm_rows() -> list[dict[str, Any]]:
    def result(item_id, news_id, summary, symbols, themes, direction, scope, rationale):
        version = NEWS_PROMPT_VERSION if themes else NEWS_LLM_VERSION
        return {
            "id": item_id,
            "news_item_id": news_id,
            "prompt_version": version,
            "llm_model": LLM_MODEL,
            "llm_input_hash": _sha(f"{version}|{news_id}"),
            "llm_run_at": _at(T, 3, item_id),
            "llm_status": "done",
            "ai_summary": summary,
            "ai_symbol_candidates_json": symbols,
            "ai_theme_candidates_json": themes,
            "ai_impact_direction": direction,
            "ai_impact_scope": scope,
            "ai_impact_rationale": rationale,
            "ai_unsupported": False,
            "ingestion_run_id": 3,
        }

    return [
        result(
            1,
            1,
            "示範晶圓營收成長，先進製程需求支撐獲利。",
            [{"symbol": "TWSE:9101", "reason": "營收創新高", "confidence": "high"}],
            [{"theme": "示範車用晶片", "reason": "先進製程需求來自車用"}],
            "positive",
            "instrument",
            "營收與製程占比提升屬正面訊息。",
        ),
        result(
            2,
            2,
            "示範電腦液冷機櫃訂單增加。",
            [
                {
                    "symbol": "TWSE:9103",
                    "reason": "液冷機櫃接單",
                    "confidence": "medium",
                },
                # Not an instrument: named from the emerging roster (Issue #512).
                {"symbol": "TPEx:9801", "reason": "供應液冷零件", "confidence": "low"},
            ],
            [],
            "positive",
            "instrument",
            "訂單能見度延長。",
        ),
        result(
            3,
            4,
            "全球設備訂單連三月成長。",
            [],
            [],
            "positive",
            "market",
            "設備訂單增加反映晶圓廠擴產。",
        ),
        result(
            4,
            5,
            "雲端業者下修資本支出。",
            [],
            [],
            "negative",
            "market",
            "資本支出下修可能壓抑伺服器需求。",
        ),
        result(
            5,
            7,
            "示範散熱擴產延後，短期出貨可能受影響。",
            [],
            [],
            "negative",
            "instrument",
            "新廠延後一季可能壓抑出貨成長。",
        ),
    ]


# ---- daily candidates ----

# The scoring output of worker.candidates.compute_daily_candidates on these rows,
# frozen so the fixture never runs the scorer or reads the clock.  Refresh it
# with tools/verify/freeze_candidates.py; the backend test runs its --check.
_FROZEN_CANDIDATES = json.loads(
    (Path(__file__).with_name("fixture_candidates.json")).read_text(encoding="utf-8")
)


def _candidate_run_rows() -> list[dict[str, Any]]:
    run = _FROZEN_CANDIDATES["run"]
    return [
        {
            "id": 1,
            "trading_date": T,
            "score_version": CANDIDATE_SCORE_VERSION,
            "status": "success",
            "evaluated_signals": run["evaluated_signals"],
            "pool_count": run["pool_count"],
            "candidate_count": run["candidate_count"],
            "exclusions_json": run["exclusions_json"],
            "config_json": json.loads(json.dumps(CANDIDATE_SCORE)),
            "summary_json": run["summary_json"],
            "computed_at": _at(T, 10),
        }
    ]


def _daily_candidate_rows() -> list[dict[str, Any]]:
    return [
        {
            "id": index,
            "candidate_run_id": 1,
            "trading_date": T,
            "instrument_id": row["instrument_id"],
            "signal_id": row["signal_id"],
            "strategy": row["strategy"],
            "score_version": CANDIDATE_SCORE_VERSION,
            "total_score": row["total_score"],
            "weight_coverage": row["weight_coverage"],
            "rank": row["rank"],
            "components_json": row["components_json"],
            "reasons_json": row["reasons_json"],
            "groups_json": row["groups_json"],
            "data_as_of": T,
            "created_at": _at(T, 10),
        }
        for index, row in enumerate(_FROZEN_CANDIDATES["rows"], start=1)
    ]


PREOPEN_CHECKED_AT = _at(NEXT_SESSION, 0, 20)  # Monday 08:20 Taipei


def _preopen_rows() -> list[dict[str, Any]]:
    """The 08:20 pre-open check of T's list (Issue #755), as worker.preopen writes it
    (test_verify_fixture checks it against app.preopen_news.check_rows): 9101 has news 1,
    linked by symbols_json, collected after the list (PREOPEN_NEWS_COLLECTED_AT) and
    judged positive; the other two have none."""

    news = {INSTRUMENT_IDS["9101"]: [(1, "positive")]}
    rows = []
    for index, row in enumerate(_FROZEN_CANDIDATES["rows"], start=1):
        entries = news.get(row["instrument_id"], [])
        directions = [direction for _, direction in entries]
        rows.append(
            {
                "id": index,
                "list_date": T,
                "candidate_run_id": 1,
                "instrument_id": row["instrument_id"],
                "rank": row["rank"],
                "window_start": _at(T, 10),
                "checked_at": PREOPEN_CHECKED_AT,
                "news_count": len(entries),
                "positive": directions.count("positive"),
                "negative": directions.count("negative"),
                "mixed": directions.count("mixed"),
                "unknown": directions.count("unknown"),
                "unscored": directions.count(None),
                "news_json": [
                    {"news_id": news_id, "direction": direction}
                    for news_id, direction in entries
                ],
                # worker.news_llm.PROMPT_VERSION, the version the check reads (not the
                # score config's news_v3); test_verify_fixture compares with check_rows.
                "prompt_version": NEWS_LLM_VERSION,
            }
        )
    return rows


_NOTES = {
    "9101": (
        "突破 20 日高點且量比 1.6，所屬半導體產業熱度第 1。",
        "進場參考突破價，跌破停損價出場。",
        "營收動能若放緩，突破可能失敗。",
    ),
    "9103": (
        "突破整理區間，液冷機櫃新聞偏多。",
        "依突破價進場，目標價為規則數值。",
        "電腦及週邊族群熱度第 2，資金集中度低於半導體。",
    ),
    "9201": (
        "上櫃矽材突破 20 日高點，外資投信同步買超。",
        "停損設於規則失效價。",
        "成交量偏低，價格波動可能放大。",
    ),
}


def _candidate_note_rows() -> list[dict[str, Any]]:
    symbols = {item_id: symbol for symbol, item_id in INSTRUMENT_IDS.items()}
    rows = []
    for index, candidate in enumerate(_daily_candidate_rows(), start=1):
        selection, levels, risks = _NOTES[symbols[candidate["instrument_id"]]]
        rows.append(
            {
                "id": index,
                "daily_candidate_id": candidate["id"],
                "candidate_run_id": 1,
                "trading_date": T,
                "prompt_version": CANDIDATE_NOTE_PROMPT_VERSION,
                "llm_model": LLM_MODEL,
                "llm_input_hash": _sha(
                    f"{CANDIDATE_NOTE_PROMPT_VERSION}|{candidate['id']}"
                ),
                "llm_run_at": _at(T, 10, 10 + index),
                "llm_status": "done",
                "ai_selection": selection,
                "ai_levels": levels,
                "ai_risks": risks,
                "ingestion_run_id": 4,
            }
        )
    return rows


# ---- portfolio ----


# 每筆風險額度 (#1508): 20,000 is 4 lots of the hold list's 9103 (98.11 − 93.20: 4,910 a
# lot) and below one lot of 9101 in both lists (379.36 − 356.82: 22,540 a lot).
PER_TRADE_RISK = 20000


def _user_setting_rows() -> list[dict[str, Any]]:
    return [
        {
            "key": "per_trade_risk",
            "value_json": PER_TRADE_RISK,
            "updated_at": _at(date(2026, 10, 1), 2),
        }
    ]


def _portfolio_rows() -> list[dict[str, Any]]:
    return [
        {
            "id": 1,
            "instrument_id": INSTRUMENT_IDS["9102"],
            "shares": 2000.0,
            "shares_integer": 2000,
            "average_cost": 150.0,
            "stop_price": 140.0,
            "risk_budget": 20000.0,
            "note": "示範庫存（虛構）",
            "updated_at": _at(date(2026, 10, 1), 2),
        }
    ]


# ---- user tracking plans (#253) ----
#
# Plan 1 comes from today's rank-1 candidate (no session after T yet); plans
# 2-6 come from earlier signals of their own, so the look-back has history.
# The sessions and results are app.tracking.track_path / settle on SERIES, the
# rules the daily plan_tracking step uses; a backend test runs that step on
# the fixture database and requires no change.

PLAN_SIGNAL_FIRST_ID = 17  # after the 16 signals of T
# id, symbol, strategy, plan date, status, levels
_PLANS = (
    (
        2,
        "9103",
        "breakout_v3",
        SESSIONS[-4],
        "triggered",
        {"breakout_price": 98.7, "invalid_price": 94.0, "target_1": 106.0},
    ),
    (
        3,
        "9201",
        "pullback_v4",
        SESSIONS[-12],
        "target_hit",
        {
            "reference_entry": 71.1,
            "pullback_low": 70.8,
            "pullback_high": 71.4,
            "invalid_price": 69.5,
            "target_1": 74.5,
        },
    ),
    (
        4,
        "9202",
        "breakout_v3",
        SESSIONS[-25],
        "expired",
        {"breakout_price": 52.0, "invalid_price": 49.0, "target_1": 57.0},
    ),
    (
        5,
        "9203",
        "breakout_v3",
        SESSIONS[-10],
        "invalidated",
        {"breakout_price": 117.0, "invalid_price": 115.0, "target_1": 121.0},
    ),
    (
        6,
        "9102",
        "breakout_v3",
        SESSIONS[-6],
        "cancelled",
        {"breakout_price": 177.0, "invalid_price": 165.0, "target_1": 196.0},
    ),
)
PLAN_CANCELLED_AFTER = SESSIONS[-4]  # plan 6 was cancelled after two sessions
PLAN_STATUS_REASONS = {
    "pending": "awaiting_entry",
    "triggered": "entry_filled",
    "target_hit": "target_1_touched",
    "invalidated": "invalid_price_touched",
    "expired": "window_ended_without_entry",
    "cancelled": "cancelled_while_pending",
}
LEVEL_KEYS = (
    "breakout_price",
    "reference_entry",
    "pullback_low",
    "pullback_high",
    "invalid_price",
    "target_1",
    "target_2",
)


def _next_session(day: date) -> date:
    return NEXT_SESSION if day == T else SESSIONS[SESSIONS.index(day) + 1]


def _plan_levels(levels: dict[str, float]) -> dict[str, float | None]:
    full = {key: levels.get(key) for key in LEVEL_KEYS}
    entry = full["breakout_price"] or full["reference_entry"]
    full["target_2"] = round(entry + 2.4 * (entry - full["invalid_price"]), 2)
    return full


def _plan_signal_rows() -> list[dict[str, Any]]:
    """The earlier signals plans 2-6 were made from (expired since)."""

    rows = []
    for offset, (_plan_id, symbol, strategy, day, _status, levels) in enumerate(_PLANS):
        exchange = SYMBOL_EXCHANGE[symbol]
        kind = "breakout" if strategy == "breakout_v3" else "pullback"
        rows.append(
            {
                "id": PLAN_SIGNAL_FIRST_ID + offset,
                "signal_key": f"analysis-{exchange}-{symbol}-{day.isoformat()}-{strategy}-1.0.0",
                "signal_date": day,
                "instrument_id": INSTRUMENT_IDS[symbol],
                "strategy_version_id": STRATEGY_IDS[strategy],
                "status": "expired",
                "entry_type": kind,
                **_plan_levels(levels),
                "rationale": f"{kind}=passed; required inputs complete",
                "data_cutoff": f"{day.isoformat()} 13:30 Asia/Taipei",
                "source_report": "twse" if exchange == "TWSE" else "tpex",
                "earliest_execution_date": _next_session(day),
                "data_quality": "complete",
                "rule_evidence_json": {
                    "strategy": strategy,
                    "strategy_version": "1.0.0",
                    "confidence_semantics": SIGNAL_CONFIDENCE_SEMANTICS,
                    "actionable": True,
                },
                "created_at": _at(day, 10),
            }
        )
    return rows


def _plan_bars(symbol: str, day: date, cutoff: date) -> list[TrackBar]:
    """The stock's first bars after ``day``, as worker.pipeline._tracking_inputs reads them."""

    source = "twse" if SYMBOL_EXCHANGE[symbol] == "TWSE" else "tpex"
    return [
        TrackBar(
            trading_date=bar["day"],
            open=bar["open"],
            high=bar["high"],
            low=bar["low"],
            close=bar["close"],
            adj_close=bar["close"],
            volume=bar["volume"],
            is_suspended=False,
            source=source,
            data_time=_at(bar["day"], 6).isoformat(),
            factor=1.0,
            action_applied=False,
            suspension_gap=False,
        )
        for bar in SERIES[symbol]
        if day < bar["day"] <= cutoff
    ][:TRACKING_WINDOW_SESSIONS]


def _plan_specs() -> list[dict[str, Any]]:
    """Every plan's signal, status, bars and tracked path."""

    candidate = _daily_candidate_rows()[0]
    signal = next(row for row in _signal_rows() if row["id"] == candidate["signal_id"])
    specs = [
        {
            "id": 1,
            "symbol": next(
                row[2] for row in _INSTRUMENTS if row[0] == signal["instrument_id"]
            ),
            "strategy": candidate["strategy"],
            "status": "pending",
            "signal": signal,
            "daily_candidate_id": candidate["id"],
        }
    ]
    for (plan_id, symbol, strategy, _day, status, _levels), row in zip(
        _PLANS, _plan_signal_rows()
    ):
        specs.append(
            {
                "id": plan_id,
                "symbol": symbol,
                "strategy": strategy,
                "status": status,
                "signal": row,
                "daily_candidate_id": None,
            }
        )
    for spec in specs:
        signal = spec["signal"]
        levels = TrackLevels(
            entry_type=signal["entry_type"],
            breakout_price=signal["breakout_price"],
            pullback_low=signal["pullback_low"],
            pullback_high=signal["pullback_high"],
            invalid_price=signal["invalid_price"],
            target_1=signal["target_1"],
        )
        cutoff = PLAN_CANCELLED_AFTER if spec["status"] == "cancelled" else T
        bars = _plan_bars(spec["symbol"], signal["signal_date"], cutoff)
        rules = PLAN_TRACKING_RULES[PLAN_TRACKING_VERSION]
        path = track_path(levels, bars, rules=rules)
        if path.outcome_session_no:
            # The daily run of the exit session ended the plan; it is not tracked after.
            bars = bars[: path.outcome_session_no]
            path = track_path(levels, bars, rules=rules)
        spec["bars"], spec["path"] = bars, path
    return specs


PLAN_EXITS = {"target_hit": "target_1_hit", "invalidated": "invalidated"}


def _plan_outcome(spec: dict[str, Any]) -> dict[str, Any]:
    """The status fields worker.plan_tracking.plan_outcome writes for this path."""

    path, status = spec["path"], spec["status"]
    sessions = path.sessions
    # The levels above were picked for these outcomes; a changed rule or series fails here.
    assert path.first_outcome == PLAN_EXITS.get(status), spec["id"]
    assert path.executed == (status in {"triggered", *PLAN_EXITS}), spec["id"]
    values: dict[str, Any] = {
        "status": status,
        "status_reason": PLAN_STATUS_REASONS[status],
        "sessions_observed": len(sessions),
        "last_session_date": sessions[-1].trading_date if sessions else None,
        "execution_date": path.execution_date if path.executed else None,
        "execution_price": path.execution_price if path.executed else None,
        "outcome_date": None,
        "outcome_price": None,
        "result_return": None,
        "result_comparable": None,
        "incomparable_reason": None,
        "data_quality": "complete",
    }
    if status in PLAN_EXITS:
        number = path.outcome_session_no
        result = settle(path, number)
        values.update(
            outcome_date=sessions[number - 1].trading_date,
            outcome_price=path.outcome_price,
            result_return=result["return_or_risk"],
            result_comparable=result["comparable"],
            incomparable_reason=result["incomparable_reason"],
        )
    return values


def _tracking_plan_rows() -> list[dict[str, Any]]:
    rows = []
    for spec in _plan_specs():
        signal, outcome = spec["signal"], _plan_outcome(spec)
        # Every ended plan is comparable (INTENTIONALLY_EMPTY).
        assert outcome.pop("incomparable_reason") is None, spec["id"]
        created = _at(T, 13, 40) if spec["id"] == 1 else _at(signal["signal_date"], 13)
        cancelled = (
            _at(PLAN_CANCELLED_AFTER, 4) if spec["status"] == "cancelled" else None
        )
        last = outcome["last_session_date"]
        from_candidate = spec["daily_candidate_id"] is not None
        rows.append(
            {
                "id": spec["id"],
                "instrument_id": signal["instrument_id"],
                "signal_id": signal["id"],
                "daily_candidate_id": spec["daily_candidate_id"],
                "source_kind": "candidate" if from_candidate else "stock",
                "strategy": spec["strategy"],
                "strategy_version_id": signal["strategy_version_id"],
                "formula_version": INSTITUTIONAL_FLOW_FORMULA_VERSION,
                "score_version": CANDIDATE_SCORE_VERSION if from_candidate else None,
                "tracking_version": PLAN_TRACKING_VERSION,
                "plan_date": signal["signal_date"],
                "earliest_execution_date": signal["earliest_execution_date"],
                "entry_type": signal["entry_type"],
                **{key: signal[key] for key in LEVEL_KEYS},
                "window_sessions": TRACKING_WINDOW_SESSIONS,
                **outcome,
                "created_at": created,
                # The daily step (20:30 Taipei) last changed the plan on its last session.
                "updated_at": cancelled or (_at(last, 12, 30) if last else created),
                "cancelled_at": cancelled,
            }
        )
    return rows


def _tracking_plan_session_rows() -> list[dict[str, Any]]:
    rows = []
    for spec in _plan_specs():
        for bar, session in zip(spec["bars"], spec["path"].sessions):
            rows.append(
                {
                    "id": len(rows) + 1,
                    "plan_id": spec["id"],
                    "session_date": session.trading_date,
                    "session_no": session.session_no,
                    "status": session.status,
                    "reason": session.reason,
                    "ohlc_json": {
                        "open": bar.open,
                        "high": bar.high,
                        "low": bar.low,
                        "close": bar.close,
                        "adj_close": bar.adj_close,
                    },
                    "adjusted_ohlc_json": session.adjusted,
                    "entry_trigger": session.breakout_trigger
                    or session.pullback_trigger,
                    "target_trigger": session.target_trigger,
                    "invalid_trigger": session.invalid_trigger,
                    "suspended": session.suspended,
                    "comparable": session.comparable,
                    "execution_price": session.execution_price,
                    "source": session.source,
                    "data_time": session.data_time,
                }
            )
    return rows


# ---- quarterly reports (the stock page 財務 tab, Issue #528) ----

FUNDAMENTAL_SOURCE = "mops_fundamental"


def _fundamental_rows() -> list[dict[str, Any]]:
    """9101's reports: Q1 without 營業收入 (來源未提供), Q2, and a Q3 whose 出表日 is
    after T, which the stock API must leave out (its cutoff is the latest bar, T)."""

    def report(item_id, period_end, quarter, announced, revenue, eps):
        return {
            "id": item_id,
            "instrument_id": INSTRUMENT_IDS["9101"],
            "period_end": period_end,
            "fiscal_period": f"Q{quarter}",
            "announcement_date": announced,
            "revenue": revenue,
            "eps": eps,
            "data_json": {
                "出表日期": f"{announced.year - 1911}{announced:%m%d}",
                "年度": str(period_end.year - 1911),
                "季別": str(quarter),
                "公司代號": "9101",
            },
            "source": FUNDAMENTAL_SOURCE,
            "data_as_of": period_end.isoformat(),
            "collected_at": _at(announced, 9, 30),
        }

    return [
        report(1, date(2026, 3, 31), 1, date(2026, 5, 15), None, 1.12),
        report(2, date(2026, 6, 30), 2, date(2026, 8, 14), 12_345_678.0, 2.35),
        report(3, date(2026, 9, 30), 3, T + timedelta(days=20), 19_000_000.0, 3.6),
    ]


# ---- monthly revenue (the stock page 財務 tab's 月營收 card, Issue #530) ----

MONTHLY_REVENUE_SOURCE = "mops_t187ap05"


def _monthly_revenue_rows() -> list[dict[str, Any]]:
    """9101's months: July without 去年同月增減 (來源未提供), August, September, and an
    October whose deadline is after T, which the stock API must leave out."""

    def month(item_id, first_day, announced, revenue, prior, yoy, cumulative):
        return {
            "id": item_id,
            "instrument_id": INSTRUMENT_IDS["9101"],
            "revenue_month": first_day,
            "revenue": revenue,
            "prior_year_revenue": prior,
            "yoy": yoy,
            "cumulative_revenue": cumulative,
            "announcement_date": announced,
            "source": MONTHLY_REVENUE_SOURCE,
            "raw_payload_id": 9,
            "data_json": {
                "出表日期": f"{announced.year - 1911}{announced:%m%d}",
                "資料年月": f"{first_day.year - 1911}{first_day:%m}",
                "公司代號": "9101",
                "announcement_basis": "release_date",
            },
            "data_as_of": (
                date(first_day.year, first_day.month + 1, 1) - timedelta(days=1)
            ).isoformat(),
            "collected_at": _at(announced, 9, 30),
        }

    return [
        month(
            1, date(2026, 7, 1), date(2026, 8, 10), 4_100_000.0, 0.0, None, 28_000_000.0
        ),
        month(
            2,
            date(2026, 8, 1),
            date(2026, 9, 10),
            4_250_000.0,
            4_393_000.0,
            -3.255,
            32_250_000.0,
        ),
        month(
            3,
            date(2026, 9, 1),
            date(2026, 10, 12),
            4_600_000.0,
            3_980_000.0,
            15.578,
            36_850_000.0,
        ),
        month(
            4,
            date(2026, 10, 1),
            T + timedelta(days=25),
            4_700_000.0,
            4_000_000.0,
            17.5,
            41_550_000.0,
        ),
    ]


# ---- 主流族群前 20 (mainstream_v1, #768; the today page's second list, #769) ----
# The fixture has SESSION_COUNT bars and groups of three, so worker.mainstream cannot compute a list
# (it needs WINDOW + 1 bars and MIN_MEMBERS in the universe). This is a stored computed run written
# the same way over what the fixture has: each stock's return from its first fixture close to T
# (in place of the close WINDOW bars before), groups of at least MAINSTREAM_MIN_MEMBERS, and
# app.mainstream's top third, overlap rule, G and list size. /api/mainstream reads the stored rows.
MAINSTREAM_MIN_MEMBERS = 3


def _fixture_return(symbol: str) -> float:
    bars = SERIES[symbol]
    return bars[-1]["close"] / bars[0]["close"] - 1.0


def _mainstream_plan() -> tuple[
    float, dict[int, float], list[tuple[str, float, int]], int
]:
    from app.mainstream import DEDUP_OVERLAP, GROUP_COUNT, top_count

    index_return = _fixture_return("TAIEX")
    returns = {
        INSTRUMENT_IDS[symbol]: _fixture_return(symbol)
        for _id, _exchange, symbol, *_rest in STOCKS
        if symbol not in LIFECYCLE
    }
    scored = []
    for group_id, (_board, symbols, _rank, _quality) in GROUP_PLAN.items():
        ids = sorted(
            (INSTRUMENT_IDS[s] for s in symbols if INSTRUMENT_IDS[s] in returns),
            key=lambda i: -returns[i],
        )
        if len(ids) < MAINSTREAM_MIN_MEMBERS:
            continue
        top = ids[: top_count(len(ids))]
        strength = sum(returns[i] for i in top) / len(top) - index_return
        scored.append((strength, group_id, ids))
    scored.sort(key=lambda row: (-row[0], row[1]))
    chosen: list[tuple[str, float, int]] = []
    covered: set[int] = set()
    for strength, group_id, ids in scored:
        if len(chosen) == GROUP_COUNT:
            break
        if len(set(ids) & covered) / len(ids) >= DEDUP_OVERLAP:
            continue
        chosen.append((group_id, strength, len(ids)))
        covered |= set(ids)
    return index_return, returns, chosen, len(scored)


def _mainstream_run_rows() -> list[dict[str, Any]]:
    from app.mainstream import (
        GROUP_COUNT,
        MAINSTREAM_CONFIG,
        MAINSTREAM_VERSION,
        WINDOW,
        top_count,
    )

    index_return, returns, chosen, ranked = _mainstream_plan()
    types = {group["id"]: group["group_type"] for group in GROUPS}
    return [
        {
            "id": 1,
            "trading_date": T,
            "version": MAINSTREAM_VERSION,
            "status": "computed",
            "window": WINDOW,
            "group_count": GROUP_COUNT,
            "universe_count": len(returns),
            "ranked_group_count": ranked,
            "item_count": len(_mainstream_item_rows()),
            "index_return": index_return,
            "groups_json": [
                {
                    "group_id": group_id,
                    "group_type": types[group_id],
                    "strength": strength,
                    "rank": rank,
                    "member_count": count,
                    "top_count": top_count(count),
                }
                for rank, (group_id, strength, count) in enumerate(chosen, start=1)
            ],
            "config_json": dict(MAINSTREAM_CONFIG),
            "computed_at": _at(T, 10, 5),
        }
    ]


def _mainstream_item_rows() -> list[dict[str, Any]]:
    from app.mainstream import LIST_SIZE, MAINSTREAM_VERSION, tie_key

    index_return, returns, chosen, _ranked = _mainstream_plan()
    owners: dict[int, list[str]] = {}
    for group_id, _strength, _count in chosen:
        for symbol in GROUP_PLAN[group_id][1]:
            instrument_id = INSTRUMENT_IDS[symbol]
            if instrument_id in returns:
                owners.setdefault(instrument_id, []).append(group_id)
    ordered = sorted(owners, key=lambda i: (-returns[i], tie_key(T, i)))[:LIST_SIZE]
    return [
        {
            "id": rank,
            "mainstream_run_id": 1,
            "trading_date": T,
            "instrument_id": instrument_id,
            "version": MAINSTREAM_VERSION,
            "rank": rank,
            "return_w": returns[instrument_id],
            "excess_w": returns[instrument_id] - index_return,
            "group_ids_json": owners[instrument_id],
        }
        for rank, instrument_id in enumerate(ordered, start=1)
    ]


# ---- H2 名單 (explore_research_v2_X2, #881; the page is #882) ----
# The fixture has SESSION_COUNT bars, fewer than app.h2_list.WINDOW, so worker.h2_list would
# list every member with a null value. This is a stored computed run written over what the
# fixture has: the universe is app.h2_list's (stock/ipo with a bar on T and 20 bars averaging
# MIN_AVERAGE_LOTS), each value is T's close over the highest high of all its fixture bars
# (in place of the last WINDOW), and H2_MISSING keeps a null value, ranked last as the
# definition ranks a missing one, so the page has one to show. No fixture bar is suspended or off
# the sessions, so the suspended rule and the session filter change nothing here and are not
# repeated. /api/h2 reads the stored rows.
H2_MISSING = {"9204"}


def _h2_plan() -> tuple[list[tuple[int, float | None, float]], int]:
    from app.h2_list import LIQUIDITY_BARS, LIST_SIZE, MIN_AVERAGE_LOTS, tie_key

    members = []
    for instrument_id, _exchange, symbol, _name, kind, *_rest in _INSTRUMENTS:
        bars = SERIES.get(symbol, [])
        if kind not in ("stock", "ipo") or not bars or bars[-1]["day"] != T:
            continue
        lots = sum(row["volume"] for row in bars[-LIQUIDITY_BARS:]) / LIQUIDITY_BARS
        if lots / 1000 < MIN_AVERAGE_LOTS:
            continue
        top = max(row["high"] for row in bars)
        value = None if symbol in H2_MISSING else bars[-1]["close"] / top - 1.0
        members.append((instrument_id, value, bars[-1]["close"]))
    members.sort(key=lambda row: (row[1] is None, -(row[1] or 0.0), tie_key(T, row[0])))
    return members[:LIST_SIZE], len(members)


def _h2_run_rows() -> list[dict[str, Any]]:
    from app.h2_list import DEFINITIONS_SHA256, H2_CONFIG, H2_VERSION

    items, universe = _h2_plan()
    return [
        {
            "id": 1,
            "trading_date": T,
            "strategy": "h2",
            "version": H2_VERSION,
            "definitions_sha256": DEFINITIONS_SHA256,
            "status": "computed",
            "universe_count": universe,
            "item_count": len(items),
            "config_json": dict(H2_CONFIG),
            "computed_at": _at(T, 10, 6),
        }
    ]


def _h2_item_rows() -> list[dict[str, Any]]:
    from app.h2_list import H2_VERSION

    items, _universe = _h2_plan()
    return [
        {
            "id": rank,
            "run_id": 1,
            "trading_date": T,
            "instrument_id": instrument_id,
            "strategy": "h2",
            "version": H2_VERSION,
            "rank": rank,
            "close": close,
            "values_json": {"high_gap_240": value},
        }
        for rank, (instrument_id, value, close) in enumerate(items, start=1)
    ]


# ---- X4 名單 (explore_research_v2_X4, #1016; the page is #1019) ----
# Hand-set values of T over the H2 universe (_h2_plan: the same universe rule), not computed from
# the fixture's revenues and statements: the page shows what the API returns, and the
# computation is locked by backend/tests/test_x4_list.py. Four of the seven members pass both
# filters (fewer than 20: the head writes 4 檔); each yield is its quarter's EPS × 4 over T's
# close, so the rows read as the definition says. 9202 had a loss a year before, 9103's latest
# revenue month is the one before the others'. /api/strategy-lists/x4 reads the stored rows.
# symbol -> (revenue_yoy, revenue month, quarter end, quarter EPS, EPS a year before)
X4_PLAN: dict[str, tuple[float, date, date, float, float]] = {
    "9201": (0.2512, date(2026, 10, 1), date(2026, 9, 30), 3.21, 2.1),
    "9202": (0.0845, date(2026, 10, 1), date(2026, 9, 30), 1.06, -0.5),
    "9101": (0.1203, date(2026, 10, 1), date(2026, 9, 30), 2.48, 1.97),
    "9103": (0.0312, date(2026, 9, 1), date(2026, 9, 30), 0.92, 0.88),
}
X4_RUN_ID = 2


def _x4_plan() -> tuple[list[tuple[int, dict[str, Any], float]], int]:
    _h2_items, universe = _h2_plan()
    ids = {
        symbol: instrument_id
        for instrument_id, _exchange, symbol, *_rest in _INSTRUMENTS
    }
    members = []
    for symbol, (yoy, month, end, eps, before) in X4_PLAN.items():
        close = SERIES[symbol][-1]["close"]
        values = {
            "eps_yield_raw": eps * 4 / close,
            "revenue_yoy": yoy,
            "revenue_month": month.isoformat(),
            "quarter_end": end.isoformat(),
            "quarter_eps": eps,
            "quarter_eps_year_before": before,
        }
        members.append((ids[symbol], values, close))
    members.sort(key=lambda row: -row[1]["eps_yield_raw"])
    return members, universe


def _x4_run_rows() -> list[dict[str, Any]]:
    from app.x4_list import DEFINITIONS_SHA256, X4_CONFIG, X4_VERSION

    items, universe = _x4_plan()
    return [
        {
            "id": X4_RUN_ID,
            "trading_date": T,
            "strategy": "x4",
            "version": X4_VERSION,
            "definitions_sha256": DEFINITIONS_SHA256,
            "status": "computed",
            "universe_count": universe,
            "item_count": len(items),
            "config_json": dict(X4_CONFIG),
            "computed_at": _at(T, 10, 7),
        }
    ]


def _x4_item_rows() -> list[dict[str, Any]]:
    from app.x4_list import X4_VERSION

    items, _universe = _x4_plan()
    first = len(_h2_plan()[0]) + 1
    return [
        {
            "id": first + rank - 1,
            "run_id": X4_RUN_ID,
            "trading_date": T,
            "instrument_id": instrument_id,
            "strategy": "x4",
            "version": X4_VERSION,
            "rank": rank,
            "close": close,
            "values_json": values,
        }
        for rank, (instrument_id, values, close) in enumerate(items, start=1)
    ]


# ---- 近 60 日入選過 (#1021): two earlier stored lists of each strategy ----
# Hand-set runs on EARLIER_LIST_DAYS (the fifth and second sessions before T), so recent_picks has
# three stored lists of 60 sessions (the page writes 「近 3 個交易日（名單從 MM/DD 起）」): T's first
# stock in all three, its second in the later one, and one stock off T's list (RECENT_EXTRA) in both,
# so it reads 「今日未入選」 and sorts after T's second (the same count, listed earlier).
EARLIER_LIST_DAYS = (SESSIONS[-6], SESSIONS[-3])
RECENT_EXTRA = {"h2": "9206", "x4": "9102"}
EARLIER_RUN_ID = 10


def _earlier_lists() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    from app.h2_list import DEFINITIONS_SHA256, H2_CONFIG, H2_VERSION
    from app.x4_list import X4_CONFIG, X4_VERSION

    ids = {symbol: instrument_id for instrument_id, _e, symbol, *_rest in _INSTRUMENTS}
    closes = {symbol: bars[-1]["close"] for symbol, bars in SERIES.items() if bars}
    by_id = {instrument_id: symbol for symbol, instrument_id in ids.items()}
    h2_ids = [instrument_id for instrument_id, _v, _c in _h2_plan()[0]]
    x4_ids = [instrument_id for instrument_id, _v, _c in _x4_plan()[0]]
    plans = (
        ("h2", H2_VERSION, H2_CONFIG, h2_ids, {"high_gap_240": -0.05}),
        ("x4", X4_VERSION, X4_CONFIG, x4_ids, dict(_x4_plan()[0][0][1])),
    )
    runs: list[dict[str, Any]] = []
    items: list[dict[str, Any]] = []
    next_item = len(_h2_plan()[0]) + len(_x4_plan()[0]) + 1
    for key, version, config, today_ids, values in plans:
        extra = ids[RECENT_EXTRA[key]]
        for n, day in enumerate(EARLIER_LIST_DAYS):
            listed = [today_ids[0], extra] + ([today_ids[1]] if n == 1 else [])
            run_id = EARLIER_RUN_ID + len(runs)
            runs.append(
                {
                    "id": run_id,
                    "trading_date": day,
                    "strategy": key,
                    "version": version,
                    "definitions_sha256": DEFINITIONS_SHA256,
                    "status": "computed",
                    "universe_count": 7,
                    "item_count": len(listed),
                    "config_json": dict(config),
                    "computed_at": _at(day, 10, 6),
                }
            )
            for rank, instrument_id in enumerate(listed, start=1):
                items.append(
                    {
                        "id": next_item,
                        "run_id": run_id,
                        "trading_date": day,
                        "instrument_id": instrument_id,
                        "strategy": key,
                        "version": version,
                        "rank": rank,
                        "close": closes.get(by_id[instrument_id]),
                        "values_json": dict(values),
                    }
                )
                next_item += 1
    return runs, items


# ---- theme heat (Issue #1017): hand-set rows of T, not computed from the fixture ----

# group id -> (rank, heat, quality, available weight, percentiles, raw values, news counts)
HEAT_PLAN: dict[str, tuple[Any, ...]] = {
    AI_SERVER_ID: (
        1,
        0.82,
        "complete",
        1.0,
        [1.0, 1.0, 0.0, 1.0, 1.0, 1.0],
        [0.0412, 0.0935, 1.21, 0.034, 0.6667, 2.5],
        (6, 18),
    ),
    PACKAGING_ID: (
        2,
        0.18,
        "partial",
        0.88,
        [0.0, 0.0, 1.0, None, 0.0, 0.0],
        [-0.0128, 0.0106, 1.38, None, 0.3333, 0.0],
        (1, 4),
    ),
}


def _theme_heat_run_rows() -> list[dict[str, Any]]:
    from app.theme_heat import THEME_HEAT_CONFIG, THEME_HEAT_VERSION

    return [
        {
            "id": 1,
            "trading_date": T,
            "version": THEME_HEAT_VERSION,
            "status": "computed",
            "theme_count": len(HEAT_PLAN),
            "ranked_count": len(HEAT_PLAN),
            "news_status": "available",
            "news_through_id": len(_news_rows()),
            "config_json": dict(THEME_HEAT_CONFIG),
            "computed_at": datetime.combine(T, time(13, 40)),
        }
    ]


def _theme_heat_score_rows() -> list[dict[str, Any]]:
    from app.theme_heat import COMPONENTS, THEME_HEAT_VERSION

    rows = []
    for index, (group_id, plan) in enumerate(HEAT_PLAN.items(), start=1):
        rank, heat, quality, weight, percentiles, raws, (recent, prior) = plan
        members = len(GROUP_PLAN[group_id][1])
        rows.append(
            {
                "id": index,
                "run_id": 1,
                "trading_date": T,
                "group_id": group_id,
                "version": THEME_HEAT_VERSION,
                "rank": rank,
                "heat": heat,
                "quality": quality,
                "member_count": members,
                "eligible_members": members,
                "available_weight": weight,
                "components_json": {
                    component: {"raw": raw, "percentile": percentile}
                    for component, raw, percentile in zip(COMPONENTS, raws, percentiles)
                },
                "details_json": {
                    "flow_members": members if percentiles[3] is not None else 0,
                    "news_recent": recent,
                    "news_prior": prior,
                },
            }
        )
    return rows


# ---- assembled tables (insertion order respects foreign keys) ----


# ---- the pre-market AI reading of T's list (#1042) ----
#
# Session NEXT_SESSION (Monday) reads T's list: a failed champion run (sequence 1),
# then the done one (sequence 2) the page shows, and a done shadow run of another
# version that is never shown. The pool is T's three today-list stocks and 9204
# (no chips: the no-data case), which is no today-list stock and has no price.
PREMARKET_PROMPT_VERSION = "premarket_v1"  # worker.premarket_reading.PROMPT_VERSION
PREMARKET_SESSION = NEXT_SESSION
PREMARKET_NEWS_ID = 1
PREMARKET_SHADOW_TEXT = "影子版本的大盤理由（不顯示）"
PREMARKET_POOL = (
    "9101",
    "9204",
    "9103",
    "9201",
)  # input order; the page puts the list first
PREMARKET_ACTIONS = {
    "9101": ("keep", None, "根據示範晶圓營收創新高的新聞與外資買超，推論突破型態維持"),
    "9204": ("defer", None, "根據示範生技沒有籌碼資料，推論方向不明，暫緩判讀"),
    "9103": (
        "reprice",
        {"max_gap_pct": 0.05, "max_gap_down_pct": 0.03, "min_risk_reward": 1.5},
        "根據伺服器需求升溫的新聞，推論開盤可能跳空，價位依開盤價重算",
    ),
    "9201": ("keep", None, "根據上櫃矽材外資投信同步買超，推論型態維持"),
}


def _premarket_levels() -> dict[str, dict[str, Any]]:
    """T's today-list rule levels as the job stores them (premarket_input.rule_levels,
    app.candidate_view._levels; every list stock is a breakout)."""

    signals = {row["id"]: row for row in _signal_rows()}
    names = {item_id: symbol for symbol, item_id in INSTRUMENT_IDS.items()}
    out = {}
    for row in _FROZEN_CANDIDATES["rows"]:
        signal = signals[row["signal_id"]]
        entry, invalid, target = (
            signal["breakout_price"],
            signal["invalid_price"],
            signal["target_1"],
        )
        out[names[row["instrument_id"]]] = {
            "rank": row["rank"],
            "strategy": row["strategy"],
            "entry_type": signal["entry_type"],
            "entry": entry,
            "entry_zone": {"low": entry, "high": entry},
            "invalid_price": invalid,
            "target_1": target,
            "target_2": signal["target_2"],
            "risk_reward": round((target - entry) / (entry - invalid), 4),
            "risk_reward_basis": "entry_price",
            "earliest_execution_date": NEXT_SESSION.isoformat(),
        }
    return out


def _premarket_input() -> dict[str, Any]:
    names = {row[2]: row[3] for row in _INSTRUMENTS}
    levels = _premarket_levels()
    news_title = next(
        row["title"] for row in _news_rows() if row["id"] == PREMARKET_NEWS_ID
    )
    news = {
        "id": PREMARKET_NEWS_ID,
        "time": "2026-10-16 20:00",
        "source": DOMESTIC_SOURCE,
        "title": news_title,
    }
    candidates = []
    for symbol in PREMARKET_POOL:
        item: dict[str, Any] = {
            "symbol": symbol,
            "exchange": SYMBOL_EXCHANGE[symbol],
            "name": names[symbol],
            "pool_sources": [{"source": f"today_list#{levels[symbol]['rank']}"}]
            if symbol in levels
            else [{"source": "watchlist"}],
            "on_today_list": symbol in levels,
            "price": {"date": T.isoformat(), "close": SERIES[symbol][-1]["close"]},
            "chips": {"status": "missing"} if symbol in NO_CHIPS else {"days": 5},
            "groups": [],
            "news": [news] if symbol == "9101" else [],
        }
        if symbol in levels:
            item["strategy_levels"] = levels[symbol]
        candidates.append(item)
    return {
        "session_date": PREMARKET_SESSION.isoformat(),
        "list_date": T.isoformat(),
        "cutoff_taipei": f"{PREMARKET_SESSION.isoformat()} 08:15",
        "taiex": {"date": T.isoformat(), "freshness": "latest"},
        "us_indices": {code: {"freshness": "latest"} for code in US_INDEX_SYMBOLS},
        "tx_futures": {"day": {"date": T.isoformat()}, "night": {"status": "missing"}},
        "overnight_news_stats": {"total": 1, "ai_done": 1},
        "market_news": [news],
        "groups": {SEMICONDUCTOR_ID: "半導體業"},
        "candidates": candidates,
    }


def _premarket_output(market_reason: str) -> dict[str, Any]:
    return {
        "market": {
            "stance": "bullish",
            "confidence": "medium",
            "reasons": [{"text": market_reason, "refs": ["us:SOX", "tx:day"]}],
        },
        "sectors": [
            {
                "group_id": SEMICONDUCTOR_ID,
                "name": "半導體業",
                "direction": "positive",
                "reasons": [
                    {
                        "text": "根據示範晶圓營收創新高的新聞，推論半導體族群可能正向",
                        "refs": [f"news:{PREMARKET_NEWS_ID}"],
                    }
                ],
            }
        ],
        "candidates": [
            {
                "symbol": symbol,
                "action": PREMARKET_ACTIONS[symbol][0],
                "reprice_rule": PREMARKET_ACTIONS[symbol][1],
                "reasons": [{"text": PREMARKET_ACTIONS[symbol][2], "refs": []}],
            }
            for symbol in PREMARKET_POOL
        ],
        "data_gaps": ["台指期夜盤沒有資料，大盤判讀只依美股與日盤"],
    }


def _premarket_reading_rows() -> list[dict[str, Any]]:
    payload = _premarket_input()
    base = {
        "session_date": PREMARKET_SESSION,
        "list_date": T,
        "trigger": "scheduler",
        "prompt_sha256": _sha("premarket_v1 prompt"),
        "schema_sha256": _sha("premarket_v1 schema"),
        "model_alias": "sonnet",
        "pool_phase": "morning",
        "cutoff_at": _at(PREMARKET_SESSION, 0, 15),
        "input_hash": _sha(json.dumps(payload, sort_keys=True)),
        "input_json": payload,
        "checks_json": {},
        "usage_json": {"input_tokens": 9000, "output_tokens": 1500},
    }
    failed = {
        **base,
        "id": 1,
        "role": "champion",
        "sequence": 1,
        "prompt_version": PREMARKET_PROMPT_VERSION,
        "llm_model": None,
        "status": "failed",
        "reason": "timeout",
        "error": "timeout: claude -p took over 300 s",
        "output_json": None,
        "attempts": 1,
        "attempts_json": [{"reason": "timeout", "duration_ms": 300000}],
        "duration_ms": 300000,
        "started_at": _at(PREMARKET_SESSION, 0, 21),
        "finished_at": _at(PREMARKET_SESSION, 0, 26),
    }
    done = {
        **base,
        "id": 2,
        "role": "champion",
        "sequence": 2,
        "prompt_version": PREMARKET_PROMPT_VERSION,
        "llm_model": LLM_MODEL,
        "status": "done",
        "reason": None,
        "error": None,
        "output_json": _premarket_output("根據費半與加權日盤收高，推論台股開盤偏多"),
        "attempts": 1,
        "attempts_json": [{"reason": None, "duration_ms": 90000}],
        "duration_ms": 90000,
        "started_at": _at(PREMARKET_SESSION, 0, 27),
        "finished_at": _at(PREMARKET_SESSION, 0, 29),
    }
    shadow = {
        **done,
        "id": 3,
        "role": "shadow",
        "sequence": 1,
        "prompt_version": "premarket_v2",
        "output_json": _premarket_output(PREMARKET_SHADOW_TEXT),
    }
    return [failed, done, shadow]


def _premarket_stock_rows() -> list[dict[str, Any]]:
    levels = _premarket_levels()
    rows = []
    for reading_id, version, role in (
        (2, PREMARKET_PROMPT_VERSION, "champion"),
        (3, "premarket_v2", "shadow"),
    ):
        for position, symbol in enumerate(PREMARKET_POOL, start=1):
            action, rule, text = PREMARKET_ACTIONS[symbol]
            item_id = INSTRUMENT_IDS[symbol]
            rows.append(
                {
                    "id": len(rows) + 1,
                    "reading_id": reading_id,
                    "session_date": PREMARKET_SESSION,
                    "prompt_version": version,
                    "role": role,
                    "instrument_id": item_id,
                    "symbol": symbol,
                    "position": position,
                    "on_today_list": symbol in levels,
                    "pool_sources_json": _premarket_input()["candidates"][position - 1][
                        "pool_sources"
                    ],
                    "levels_json": levels.get(symbol),
                    "action": action,
                    "reprice_rule_json": rule,
                    "reasons_json": [{"text": text, "refs": []}],
                }
            )
    return rows


# ---- the AI list (#1146) ----
#
# Session T's done list (list date the session before T) and NEXT_SESSION's failed run
# (timeout): the page shows T's list with 「今天的 AI 名單沒有產出」 (or 「10/19 的…」) and
# the 「10/16 的名單」 badge (1/4 Q1-5 A). The CI runs on a later real date, so the list
# is never today's and two picks hold to 2099-12-31 to keep their levels shown: 9101 a
# breakout, 9103 a pullback with a corporate action after the list date (the warning),
# 9201 a pick whose levels failed the check, 9204 one past its validity.
AI_LIST_PROMPT_VERSION = "ai_list_v1"  # worker.ai_list_reading.PROMPT_VERSION
AI_LIST_SESSION = T
AI_LIST_DATE = SESSIONS[-2]
AI_LIST_FAILED_SESSION = NEXT_SESSION
AI_LIST_FAR = date(2099, 12, 31)
AI_LIST_CORPORATE = "9103"
AI_LIST_PICKS = (
    # symbol, setup, entry type, shown, valid_until, reason
    (
        "9101",
        "breakout",
        "breakout",
        True,
        AI_LIST_FAR,
        "根據示範晶圓營收創新高的新聞與收盤創 20 日新高，推論突破格局成形",
    ),
    (
        "9103",
        "pullback_support",
        "pullback",
        True,
        AI_LIST_FAR,
        "根據伺服器需求升溫的新聞與回測 20 日均線，推論回檔到支撐",
    ),
    (
        "9201",
        "chip_accumulation",
        "breakout",
        False,
        AI_LIST_FAR,
        "根據外資投信同步買超，推論籌碼集中",
    ),
    (
        "9204",
        "theme_momentum",
        "breakout",
        True,
        date(2026, 10, 20),
        "根據生技族群轉強，推論題材發酵",
    ),
)


def _ai_close(symbol: str) -> float:
    return next(bar["close"] for bar in SERIES[symbol] if bar["day"] == AI_LIST_DATE)


def _ai_display(symbol: str, entry_type: str, until: date) -> dict[str, Any]:
    close = _ai_close(symbol)
    if entry_type == "breakout":
        low, high = round(close, 2), round(close * 1.01, 2)
        reference = low
    else:
        low, high = round(close * 0.98, 2), round(close, 2)
        reference = (low + high) / 2
    stop, target_1, target_2 = (
        round(close * 0.95, 2),
        round(close * 1.08, 2),
        round(close * 1.12, 2),
    )
    return {
        "entry": {"type": entry_type, "low": low, "high": high},
        "stop": stop,
        "target_1": target_1,
        "target_2": target_2,
        "risk_reward": round((target_1 - reference) / (reference - stop), 2),
        "valid_sessions": 5,
        "valid_until": until.isoformat(),
    }


def _ai_groups(symbol: str) -> list[dict[str, Any]]:
    """The symbol's groups as worker.premarket_input.groups_of writes them (by group id)."""

    return [
        {
            "group_id": group["id"],
            "name": group["display_name_zh"] or group["name"],
            "type": group["group_type"],
        }
        for group in sorted(GROUPS, key=lambda group: group["id"])
        if symbol in GROUP_PLAN[group["id"]][1]
    ]


def _ai_list_input() -> dict[str, Any]:
    payload = _premarket_input()
    payload["session_date"] = AI_LIST_SESSION.isoformat()
    payload["list_date"] = AI_LIST_DATE.isoformat()
    payload["level_facts_version"] = "ai_list_facts_v1"
    for item in payload["candidates"]:
        close = _ai_close(item["symbol"])
        item["level_facts"] = {
            "basis": "list_date_raw",
            "as_of": AI_LIST_DATE.isoformat(),
            "close": close,
            "high_20": {"price": close, "date": AI_LIST_DATE.isoformat()},
            "corporate_action_in_window": False,
            "corporate_action_on_session": item["symbol"] == AI_LIST_CORPORATE,
        }
        # #1504: the hold list's 同族群: 9101 (#1) and 9201 (#3) are both 半導體 and
        # 示範先進封裝 (one item), 9101 and 9103 (#2) both 示範 AI 伺服器.
        item["groups"] = _ai_groups(item["symbol"])
    return payload


def _ai_list_output() -> dict[str, Any]:
    return {
        "market": {
            "stance": "bullish",
            "confidence": "medium",
            "method": {"basis": ["us", "tx_day", "news"]},
            "reasons": [
                {
                    "text": "根據費半與加權日盤收高，推論台股開盤偏多",
                    "refs": ["us:SOX"],
                },
                {"text": "根據台指期夜盤沒有資料，推論把握只到中", "refs": []},
            ],
        },
        "sectors": _premarket_output("")["sectors"],
        "picks": [{"symbol": symbol} for symbol, *_ in AI_LIST_PICKS],
        "empty_reason": None,
        "data_gaps": [{"text": "台指期夜盤沒有資料", "refs": []}],
    }


def _ai_list_reading_rows() -> list[dict[str, Any]]:
    payload = _ai_list_input()
    base = {
        "role": "champion",
        "list_kind": "hold",
        "sequence": 1,
        "trigger": "scheduler",
        "prompt_version": AI_LIST_PROMPT_VERSION,
        "prompt_sha256": _sha("ai_list_v1 prompt"),
        "schema_sha256": _sha("ai_list_v1 schema"),
        "model_alias": "sonnet",
        "pool_phase": "morning",
        "input_hash": _sha(json.dumps(payload, sort_keys=True)),
        "input_json": payload,
        "checks_json": {},
        "usage_json": {"input_tokens": 60000, "output_tokens": 5000},
    }
    done = {
        **base,
        "id": 1,
        "session_date": AI_LIST_SESSION,
        "list_date": AI_LIST_DATE,
        "cutoff_at": _at(AI_LIST_SESSION, 0, 15),
        "llm_model": LLM_MODEL,
        "status": "done",
        "reason": None,
        "error": None,
        "output_json": _ai_list_output(),
        "market_method_json": ["us", "tx_day", "news"],
        "attempts": 1,
        "attempts_json": [{"reason": None, "duration_ms": 45000}],
        "duration_ms": 45000,
        "started_at": _at(AI_LIST_SESSION, 0, 21),
        "finished_at": _at(AI_LIST_SESSION, 0, 22),
    }
    failed = {
        **base,
        "id": 2,
        "session_date": AI_LIST_FAILED_SESSION,
        "list_date": T,
        "cutoff_at": _at(AI_LIST_FAILED_SESSION, 0, 15),
        "llm_model": None,
        "status": "failed",
        "reason": "timeout",
        "error": "timeout: claude -p took over 300 s",
        "output_json": None,
        "market_method_json": None,
        "attempts": 2,
        "attempts_json": [{"reason": "timeout", "duration_ms": 300000}] * 2,
        "duration_ms": 600000,
        "started_at": _at(AI_LIST_FAILED_SESSION, 0, 21),
        "finished_at": _at(AI_LIST_FAILED_SESSION, 0, 31),
    }
    return [done, failed]


def _ai_list_pick_rows(
    picks: tuple = AI_LIST_PICKS,
    *,
    reading_id: int = 1,
    first_id: int = 1,
    version: str = AI_LIST_PROMPT_VERSION,
    kind: str = "hold",
) -> list[dict[str, Any]]:
    levels = _premarket_levels()
    rows = []
    for rank, (symbol, setup, entry_type, shown, until, reason) in enumerate(
        picks, start=1
    ):
        display = _ai_display(symbol, entry_type, until)
        answer = {
            "entry": {
                "type": entry_type,
                "low": {
                    "price": display["entry"]["low"],
                    "refs": [f"stock:{symbol}:high_20"],
                    "atr_multiple": 0,
                },
                "high": {
                    "price": display["entry"]["high"],
                    "refs": [f"stock:{symbol}:high_20"],
                    "atr_multiple": 0,
                },
                "condition": "若站上 20 日高點"
                if entry_type == "breakout"
                else "若回到 20 日均線附近",
            },
            "stop": {
                "price": display["stop"],
                "refs": [f"stock:{symbol}:close"],
                "atr_multiple": 0,
            },
            "target_1": {
                "price": display["target_1"],
                "refs": [f"stock:{symbol}:close"],
                "atr_multiple": 0,
            },
            "target_2": None,
            "exit_conditions": [{"text": "若外資轉為連續賣超", "refs": []}],
            "valid_sessions": 5,
        }
        check = {
            "status": "pass" if shown else "fail",
            "problems": [] if shown else [{"check": "ref_mismatch", "where": "stop"}],
            "prices": {
                "entry.low": {
                    "ref": f"stock:{symbol}:high_20",
                    "atr_multiple": 0,
                    "price": display["entry"]["low"],
                },
            },
            "rounded": [],
            "risk_reward": display["risk_reward"],
        }
        rows.append(
            {
                "id": first_id + rank - 1,
                "reading_id": reading_id,
                "session_date": AI_LIST_SESSION,
                "prompt_version": version,
                "role": "champion",
                "list_kind": kind,
                "rank": rank,
                "instrument_id": INSTRUMENT_IDS[symbol],
                "symbol": symbol,
                "pool_sources_json": [{"source": "today_list"}],
                "on_rule_list": symbol in levels,
                "setup": setup,
                "basis_json": ["technical", "news"],
                "basis_primary": "technical",
                "confidence": "medium",
                "levels_json": answer,
                "levels_check_json": check,
                "display_levels_json": display if shown else None,
                "risk_reward": display["risk_reward"] if shown else None,
                "valid_sessions": 5,
                "valid_until": until,
                "exit_conditions_json": answer["exit_conditions"],
                "reasons_json": [
                    {
                        "text": reason,
                        "refs": [f"news:{PREMARKET_NEWS_ID}"]
                        if symbol == "9101"
                        else [],
                    }
                ],
                "rule_levels_json": levels.get(symbol) if kind == "hold" else None,
            }
        )
    return rows


# ---- the AI short list (#1232; ai_short_v1, #1231) ----
#
# Session T's done short list, no failure after it: the page's default tab (短線) shows
# it with its line under the title and 「短線到期 10/22」 on each pick (checks_json
# horizon_end: T's 5th session). 9101 is on both lists (「也在持有 #1」 here, 「也在短線
# #1」 on the hold tab); 9102 is on the short list only, with levels that failed the
# check.
AI_SHORT_PROMPT_VERSION = "ai_short_v1"  # worker.ai_short_reading.PROMPT_VERSION
AI_SHORT_HORIZON_END = date(2026, 10, 22)
AI_SHORT_READING_ID = 3
AI_SHORT_PICKS = (
    (
        "9101",
        "theme_momentum",
        "breakout",
        True,
        AI_LIST_FAR,
        "根據封測題材熱度上升與收盤創 20 日新高，推論短線題材發酵",
    ),
    (
        "9102",
        "news_catalyst",
        "breakout",
        False,
        AI_LIST_FAR,
        "根據隔夜美股費半收高，推論封測股開盤有消息催化",
    ),
)


def _ai_short_reading_rows() -> list[dict[str, Any]]:
    done = _ai_list_reading_rows()[0]
    # #1504: the short list's snapshot has each of its picks (9102 too) with no
    # groups (empty lists), so its tab has no 同族群 line and T30 checks it is absent.
    candidates = [{**item, "groups": []} for item in done["input_json"]["candidates"]]
    first = candidates[0]
    candidates.append(
        {
            **first,
            "symbol": "9102",
            "exchange": SYMBOL_EXCHANGE["9102"],
            "name": next(row[3] for row in _INSTRUMENTS if row[2] == "9102"),
            "pool_sources": [{"source": "watchlist"}],
            "on_today_list": False,
            "news": [],
            "level_facts": {
                **first["level_facts"],
                "close": _ai_close("9102"),
                "high_20": {
                    "price": _ai_close("9102"),
                    "date": AI_LIST_DATE.isoformat(),
                },
                "corporate_action_on_session": False,
            },
        }
    )
    candidates[-1].pop("strategy_levels", None)
    candidates[-1]["price"] = {
        "date": T.isoformat(),
        "close": SERIES["9102"][-1]["close"],
    }
    payload = {
        **done["input_json"],
        "candidates": candidates,
        "horizon": {"sessions": 5, "end": AI_SHORT_HORIZON_END.isoformat()},
    }
    output = {
        **done["output_json"],
        "picks": [{"symbol": symbol} for symbol, *_ in AI_SHORT_PICKS],
    }
    return [
        {
            **done,
            "id": AI_SHORT_READING_ID,
            "list_kind": "short",
            "prompt_version": AI_SHORT_PROMPT_VERSION,
            "prompt_sha256": _sha("ai_short_v1 prompt"),
            "schema_sha256": _sha("ai_short_v1 schema"),
            "input_hash": _sha(json.dumps(payload, sort_keys=True)),
            "input_json": payload,
            "output_json": output,
            "checks_json": {
                "horizon_end": AI_SHORT_HORIZON_END.isoformat(),
                "theme_over_limit": [],
            },
            "started_at": _at(AI_LIST_SESSION, 0, 21),
            "finished_at": _at(AI_LIST_SESSION, 0, 23),
        }
    ]


def _ai_short_pick_rows() -> list[dict[str, Any]]:
    return _ai_list_pick_rows(
        AI_SHORT_PICKS,
        reading_id=AI_SHORT_READING_ID,
        first_id=len(AI_LIST_PICKS) + 1,
        version=AI_SHORT_PROMPT_VERSION,
        kind="short",
    )


TABLES: dict[str, list[dict[str, Any]]] = {
    "ingestion_runs": _ingestion_rows(),
    "raw_payloads": _raw_payload_rows(),
    "emerging_issuers": _emerging_issuer_rows(),
    "market_summaries": _market_summary_rows(),
    "instruments": _instrument_rows(),
    "strategy_versions": _strategy_rows(),
    "theme_groups": GROUPS,
    "group_memberships": _membership_rows(),
    "market_bars": _bar_rows(),
    "technical_indicators": _indicator_rows(),
    "chip_snapshots": _chip_rows(),
    "fundamental_snapshots": _fundamental_rows(),
    "monthly_revenues": _monthly_revenue_rows(),
    "data_quality": _data_quality_rows(),
    "group_daily_scores": _score_rows(),
    "signals": _signal_rows() + _plan_signal_rows(),
    "strategy_levels": _strategy_level_rows(),
    "news_items": _news_rows(),
    "news_llm_results": _llm_rows(),
    "candidate_runs": _candidate_run_rows(),
    "daily_candidates": _daily_candidate_rows(),
    "preopen_news_checks": _preopen_rows(),
    "candidate_llm_notes": _candidate_note_rows(),
    "mainstream_runs": _mainstream_run_rows(),
    "mainstream_items": _mainstream_item_rows(),
    # H2 and X4 in the common strategy list tables (#1014, #1016).
    "strategy_list_runs": _h2_run_rows() + _x4_run_rows() + _earlier_lists()[0],
    "strategy_list_items": _h2_item_rows() + _x4_item_rows() + _earlier_lists()[1],
    "theme_heat_runs": _theme_heat_run_rows(),
    "theme_heat_scores": _theme_heat_score_rows(),
    "tracking_plans": _tracking_plan_rows(),
    "tracking_plan_sessions": _tracking_plan_session_rows(),
    "portfolio_positions": _portfolio_rows(),
    "user_settings": _user_setting_rows(),
    "premarket_ai_readings": _premarket_reading_rows(),
    "premarket_ai_stocks": _premarket_stock_rows(),
    "ai_list_readings": _ai_list_reading_rows() + _ai_short_reading_rows(),
    "ai_list_picks": _ai_list_pick_rows() + _ai_short_pick_rows(),
}

INTENTIONALLY_EMPTY: dict[str, dict[str, str]] = {
    "ai_list_readings": {
        "ingestion_run_id": "假資料不寫 ai_list 的 ingestion run；頁面不讀它",
    },
    "ai_list_picks": {
        "pool_item_id": "假資料沒有候選池（candidate_pool_items 在 OMITTED_TABLES）",
    },
    "premarket_ai_readings": {
        "ingestion_run_id": "假資料不寫 premarket_ai 的 ingestion run；頁面不讀它",
    },
    "premarket_ai_stocks": {
        "pool_item_id": "假資料沒有候選池（candidate_pool_items 在 OMITTED_TABLES）",
        "daily_candidate_id": (
            "freeze_candidates.py 重算時不寫 daily_candidates，指回它會違反外鍵；"
            "頁面以 on_today_list 與 levels_json 判斷今日名單"
        ),
    },
    "candidate_llm_notes": {
        "llm_error": "三則筆記都是 done，沒有錯誤",
        "raw_payload_id": "LLM 筆記不保存原始回應檔",
    },
    "candidate_runs": {"zero_reason": "當日有 3 檔候選，不是零候選"},
    "chip_snapshots": {
        "raw_payload_id": "假資料不附法人原始檔",
        "institutional_raw_payload_id": "假資料不附法人原始檔",
        "margin_raw_payload_id": "假資料不附融資原始檔",
    },
    "fundamental_snapshots": {
        "roe": "官方季報開放資料沒有 ROE（正式 DB 也全為空），頁面寫「來源未提供」",
        "raw_payload_id": "假資料不附季報原始檔",
    },
    "ingestion_runs": {"error": "沒有失敗的執行；休市日的 skipped 不寫 error"},
    "market_bars": {
        "volume_raw_payload_id": "指數列不附量值月報 raw（#552）",
        "trade_count": "頁面不讀官方成交筆數（#1094，個股頁不顯示）",
    },
    "news_items": {
        "event_at": "媒體新聞用發布時間、官方公告用事件日，沒有事件時刻",
        "impact_rationale": "規則關聯不判方向（impact_direction=unknown），方向判讀在 news_llm_results",
        "event_id": "不放 events（見 OMITTED_TABLES）",
        "supersedes_id": "沒有更正或取代的新聞",
    },
    "news_llm_results": {
        "llm_error": "四筆判讀都是 done，沒有錯誤",
        "raw_payload_id": "LLM 判讀不保存原始回應檔",
    },
    "signals": {
        "confidence": "新訊號不寫信心值（SIGNAL_CONFIDENCE_SEMANTICS：未校準）",
        "execution_date": "最早可成交日 2026-10-19 休市（ingestion_runs id 5 skipped），還沒有成交",
        "execution_price": "同 execution_date",
    },
    "tracking_plans": {
        "incomparable_reason": "結束的計畫都可比較；「無法比較」的文案由到期與已取消的計畫驗",
        "ai_list_pick_id": (
            "假資料的計畫都從規則訊號建立；從 AI 名單加入的計畫（#1148）的卡片與份別"
            "（#1234）由前端 tracking.test、建立與模擬由後端 test_ai_list_plans 驗"
        ),
    },
}

OMITTED_TABLES: dict[str, str] = {
    "action_tier_snapshots": (
        "沒有預算列時首頁與行動頁即時計算 action tier（#476），結果相同；"
        "預算與即時一致由後端測試驗"
    ),
    "ai_list_scores": (
        "AI 名單對答案（#1147）只給月報（worker.cli ai-list-score-report），"
        "五頁不讀；由後端 test_ai_list_score 驗"
    ),
    "ai_list_open_checks": (
        "開盤後檢查（#1148）頁面只讀今天（CI 的實際日期）的那列，假資料的日期固定，"
        "寫了也不會顯示；「今日不適用」的文案由前端 today.test、判斷由後端"
        " test_ai_list_open_check 驗"
    ),
    "alembic_version": "migration 自己寫入 head 版本，假資料不寫",
    "candidate_pool_items": "同 candidate_pool_runs",
    "candidate_pool_runs": (
        "候選池（#1020）只給早盤 AI 判讀的輸入，短線池（short_pool_v1，#1229）"
        "只給短線名單；五頁的 API 不讀，由後端 test_candidate_pool、test_short_pool 驗"
    ),
    "corporate_actions": "沒有除權息或分割；個股頁不需還原價格",
    "day_trade_daily": (
        "借券賣出與當沖（#1089）：正式 DB 只建空表、只有研究 DB 寫入，五頁 API 不讀"
    ),
    "events": (
        "官方公告直接寫成 news_items（source_kind=official_disclosure）；"
        "有 events 時，GET 發現投影指紋不符就改寫 news_items（#476）"
    ),
    "financial_report_filings": (
        "季報上傳時間（#1100）只寫研究 DB，正式 DB 是空表；五頁的 API 不讀，"
        "由後端 test_report_filings 驗"
    ),
    "group_daily_score_archive": "只在 hot_group 版本升級時封存舊分數；假資料只有現行版本",
    "margin_lists": (
        "融資標的清單只給 analyze 判定融資條件是否適用（#392）；API 不讀，"
        "假資料的訊號直接寫好判定結果"
    ),
    "no_trade_days": (
        "官方無成交日只給資料覆蓋度頁計數（#454）；五個主導航不讀，"
        "假資料的標的每個交易日都有行情"
    ),
    "news_projection_state": (
        "新聞投影的指紋（#476）；由 worker 投影後寫入。假資料沒有 events，"
        "GET 沒有可投影的事件時不寫"
    ),
    "schedule_runs": "排程紀錄只給看門狗與系統頁",
    "schedule_run_steps": "同 schedule_runs",
    "securities_lending_daily": "同 day_trade_daily",
    "signal_evaluations": "較早的訊號只當追蹤計畫的來源；系統訊號追蹤不在五頁顯示",
    "signal_settlements": "同 signal_evaluations",
    "technical_features": "舊版特徵表；K 線與指標讀 technical_indicators",
    "insider_holdings_monthly": "同 valuation_daily（#1133 內部人持股月報）",
    "insider_pledges_monthly": "同 valuation_daily（#1133 內部人設質月報）",
    "insider_transfer_declarations": (
        "同 valuation_daily（#1133 內部人轉讓事前申報；姓名只存研究 DB）"
    ),
    "futures_night_bars": (
        "台指期夜盤（#1040）只給早盤判讀讀；五頁的 API 不讀，"
        "由後端 test_futures_night 驗"
    ),
    "index_constituent_changes": "同 valuation_daily（#1149 臺灣50、中型100 成分股調整）",
    "corporate_decisions": "同 valuation_daily（#1273 股利與減資的董事會決議）",
    "capital_reduction_terms": "同 valuation_daily（#1322 減資條件）",
    "management_changes": "同 valuation_daily（#1324 經理人異動）",
    "securities_lending_trades": "同 valuation_daily（#1328 借券成交明細）",
    "securities_lending_fee_changes": "同 valuation_daily（#1328 議借費率異動）",
    "director_shortfall_monthly": "同 valuation_daily（#1330 董監持股不足法定成數月報）",
    "stock_futures_daily": "同 valuation_daily（#1333 股票期貨每日行情）",
    "option_daily_summary": "同 valuation_daily（#1333 選擇權每標的每日摘要）",
    "taifex_contracts": "同 valuation_daily（#1333 期交所契約對標的）",
    "large_trader_positions": "同 valuation_daily（#1336 期交所大額交易人未沖銷部位）",
    "margin_ratio_adjustments": "同 valuation_daily（#1374 各股融資成數調整）",
    "fund_flows_monthly": "同 valuation_daily（#1422 SITCA 基金規模與申購買回）",
    "fund_events": "同 valuation_daily（#1422 SITCA 基金成立、合併、清算事件）",
    "block_trades": "同 valuation_daily（#1436 TWSE 上市鉅額交易）",
    "warrants": "同 valuation_daily（#1443 上櫃權證與標的）",
    "warrant_underlying_daily": "同 valuation_daily（#1443 上櫃權證每個標的每天的彙總）",
    "governance_evaluations": "同 valuation_daily（#1447 公司治理評鑑結果）",
    "io_flows": "同 valuation_daily（#1453 主計總處產業關聯表的每一格）",
    "io_sectors": "同 valuation_daily（#1453 產業關聯表各表的列、欄代碼與名稱）",
    "xbrl_investees": "同 valuation_daily（#1466 季報 XBRL 的轉投資事業表）",
    "xbrl_mainland_investees": "同 valuation_daily（#1466 季報 XBRL 的赴大陸投資、投審會上限與對大陸背書保證）",
    "xbrl_text_blocks": "同 valuation_daily（#1466 季報 XBRL 13 個文字段的 sha256 與字數）",
    "occupation_employment": "同 valuation_daily（#1487 勞動部職類別薪資調查的中行業 × 職類）",
    "patent_grants": "同 valuation_daily（#1522 智慧局專利公報的台灣申請人核准案）",
    "trademark_registrations": "同 valuation_daily（#1748 智慧局商標註冊公報的台灣權利人註冊案）",
    "us_patents": "同 valuation_daily（#1747 美國核准專利）",
    "us_patent_assignees": "同 valuation_daily（#1747 美國專利的權利人）",
    "us_patent_classes": "同 valuation_daily（#1747 美國專利的 CPC 小類）",
    "us_patent_citations": "同 valuation_daily（#1747 美國專利之間的引證）",
    "finmind_institutional_daily": "同 valuation_daily（#1755 FinMind 的上櫃三大法人早年）",
    "commodity_prices": "同 valuation_daily（#1559 EIA 油氣現貨日價與主計總處進口物價指數）",
    "industry_macro_monthly": "同 valuation_daily（#1776 外銷訂單、工業生產指數與進出口的月數列）",
    "country_etf_daily": "同 valuation_daily（#1776 國家 ETF 日線；五頁與指數名單都不讀）",
    "us_adr_daily": "台股 ADR 日線（#1792）只給 AI 名單的挑戰者 v4 讀；五頁的 API 不讀，由後端 test_us_adr_bars 驗",
    "fund_holdings": "投信基金持股（#1312）：兩份 DB 都寫，但畫面與五頁 API 都不讀，由後端 test_fund_holdings 驗",
    "premarket_ai_scores": "對答案表（#1043 寫入）；今日名單頁的早盤 AI 判讀不讀它",
    "notify_sends": "08:45 通知的發送紀錄（#1603）：只由 notify --send 寫，五頁 API 不讀",
    "workbench_flows": (
        "選股工作台族群資金流的存表（#1717）：頁面還沒上線（#1711），五頁 API 不讀；"
        "端點在表裡沒有那一天時照現算；由後端 test_workbench_flow_store 驗"
    ),
    "group_rank_snapshots": (
        "兩榜當晚名次的存檔（#1848）：只給命中率工具（#1833）讀，畫面與五頁 API 不讀；"
        "由後端 test_rank_snapshot 驗"
    ),
    "news_list_entries": (
        "新聞頁各分頁算好的清單（#1978）：fixture_db 寫完假資料後以 update_news_list 算出，"
        "不手寫；由後端 test_news_list 驗"
    ),
    "news_list_totals": "同 news_list_entries",
    "news_item_symbols": "同 news_list_entries",
    "news_list_state": "同 news_list_entries",
    "perf_rollups": (
        "API 計時的每日彙總（#1668）：只由 perf-rollup job 寫，只有系統頁「效能」讀，"
        "五頁 API 不讀；由後端 test_perf_trend 驗"
    ),
    "quarterly_statements": (
        "季度資產負債表與現金流量表（#1083）：正式 DB 只建空表、只有研究 DB 寫入，"
        "五頁 API 不讀"
    ),
    "foreign_holdings_daily": "同 valuation_daily（#1121 外資持股）",
    "index_constituents_daily": "同 valuation_daily（#1134 富櫃50 成分股）",
    "shares_outstanding_daily": "同 valuation_daily",
    "theme_cluster_members": "同 theme_cluster_runs",
    "theme_cluster_runs": (
        "量價共振分群（#1018）只給候選題材的提案；五頁的 API 不讀，"
        "由後端 test_theme_discovery 驗"
    ),
    "trading_attentions": (
        "注意股票與處置股票（#1090）：正式 DB 只建空表、只有研究 DB 寫入，五頁 API 不讀"
    ),
    "trading_calendar_days": (
        "休市表只給 analyze 推算規則最早執行日；API 不讀，"
        "假資料的訊號直接寫好 earliest_execution_date"
    ),
    "trading_disposals": "同 trading_attentions",
    "trading_halts": (
        "減資停止買賣區間（#582）；假資料的標的每個交易日都有行情，沒有停止買賣。"
        "個股頁頁首的停止買賣 badge 與原因句由後端 test_trading_halts 與前端測試驗"
    ),
    "valuation_daily": (
        "股價淨值比與發行股數（#1075）：正式 DB 只建空表、只有研究 DB 寫入，"
        "五頁 API 不讀"
    ),
}

# ---- expected API results per main page ----
#
# Endpoints are those of .claude/skills/verify-stock-lab/features/*.md, with the
# values those files carry between pages filled in: T (today board #1) is the
# semiconductor group, and E/S (its first member by price) is TWSE 9101.
# Each check is (path under /api, JSON path, expected).  JSON path segments are
# dict keys or list indexes; "[]" maps the rest of the path over a list.  A list
# compared with an int is compared by length; anything else by value.

D = T.isoformat()  # dashboard as_of, every board's trading_date, candidates' date
TOP_THEME = SEMICONDUCTOR_ID
E, S = "TWSE", "9101"
NO_DATA_STOCK = ("TPEx", "9204")
OPEN_PLANS = "tracking?status=open&page=1&page_size=20"
CLOSED_PLANS = "tracking?status=closed&page=1&page_size=20"
TARGET_PLAN = next(row for row in TABLES["tracking_plans"] if row["id"] == 3)

EXPECTED: dict[str, list[tuple[str, str, Any]]] = {
    "today": [
        ("dashboard", "as_of", D),
        # The AI list (#1146): NEXT_SESSION failed, so the latest is T's done list with
        # the failure (1/4 Q1-5 A); 9201 failed its level check, 9103 has a corporate
        # action after the list date, 9204 is past its validity.
        ("ai-list", "status", "done"),
        ("ai-list", "session_date", AI_LIST_SESSION.isoformat()),
        ("ai-list", "is_today", False),
        ("ai-list", "failure.session_date", AI_LIST_FAILED_SESSION.isoformat()),
        ("ai-list", "failure.reason", "timeout"),
        ("ai-list", "llm_model", LLM_MODEL),
        ("ai-list", "prompt_version", AI_LIST_PROMPT_VERSION),
        ("ai-list", "picks[].symbol", ["9101", "9103", "9201", "9204"]),
        ("ai-list", "picks[].levels_status", ["pass", "pass", "fail", "pass"]),
        ("ai-list", "picks[].expired", [False, False, False, True]),
        (
            "ai-list",
            "picks[].corporate_action_on_session",
            [False, True, False, False],
        ),
        ("ai-list", "picks.2.levels", None),
        # The short list (#1232): T's done list, its own (no failure); 9101 is on the
        # hold list too (rank 1), 9102 failed its level check.
        ("ai-list?kind=hold", "kind", "hold"),
        (
            "ai-list?kind=hold",
            "picks[].also_in.text",
            ["也在短線 #1", None, None, None],
        ),
        # 同族群 (#1504): two items of the hold list, none on the short list.
        ("ai-list?kind=hold", "group_overlap.items[].ranks", [[1, 2], [1, 3]]),
        (
            "ai-list?kind=hold",
            "group_overlap.items[].names",
            [["示範 AI 伺服器"], ["半導體", "示範先進封裝"]],
        ),
        ("ai-list?kind=hold", "group_overlap.no_data_ranks", []),
        ("ai-list?kind=short", "group_overlap.items", []),
        ("ai-list?kind=short", "group_overlap.text", None),
        ("ai-list?kind=short", "kind", "short"),
        ("ai-list?kind=short", "status", "done"),
        ("ai-list?kind=short", "session_date", AI_LIST_SESSION.isoformat()),
        ("ai-list?kind=short", "failure", None),
        ("ai-list?kind=short", "prompt_version", AI_SHORT_PROMPT_VERSION),
        ("ai-list?kind=short", "horizon_text", "短線到期 10/22"),
        ("ai-list?kind=short", "picks[].symbol", ["9101", "9102"]),
        ("ai-list?kind=short", "picks[].levels_status", ["pass", "fail"]),
        ("ai-list?kind=short", "picks[].also_in.text", ["也在持有 #1", None]),
        # The navbar date (#601) is the dashboard as_of; groups ship on include only.
        ("data-date", "as_of", D),
        ("dashboard?include=groups", "groups", len(GROUPS)),
        ("dashboard", "market.instruments", 8),  # 7 stocks + 1 ETF, not TAIEX
        ("dashboard", "themes", 5),
        (
            "dashboard",
            "candidates",
            5,
        ),  # 4 conditional entries (one is the ETF) + held 9102
        ("dashboard", "actions", 7),
        ("dashboard", "action_counts.held", 1),
        ("dashboard", "market_overview.trading_date", D),
        (
            "dashboard",
            "market_overview.exchanges[].status",
            ["available", "available"],
        ),
        ("dashboard", "market_overview.exchanges.0.turnover.value", 412345678901),
        (
            "dashboard",
            "market_overview.exchanges[].turnover.scope_label",
            ["集中市場總計（含 ETF、權證等）", "上櫃股票"],
        ),
        # The market page's TAIEX daily chart (Issue 549): every fixture session of the index.
        ("stocks/TWSE/TAIEX/bars?interval=day&limit=250", "data_as_of", D),
        ("stocks/TWSE/TAIEX/bars?interval=day&limit=250", "bars", len(SERIES["TAIEX"])),
        (
            "stocks/TWSE/TAIEX/bars?interval=day&limit=250",
            "sources",
            ["twse_index_fixture"],
        ),
        # The TPEx index and the TX near month (Issue #552).
        ("stocks/TPEx/TPEX/bars?interval=day&limit=250", "data_as_of", D),
        ("stocks/TPEx/TPEX/bars?interval=day&limit=250", "bars", len(SERIES["TPEX"])),
        ("stocks/TAIFEX/TX/bars?interval=day&limit=250", "bars", TX_SESSIONS),
        (
            "stocks/TAIFEX/TX/bars?interval=day&limit=250",
            "instrument.instrument_type",
            "futures",
        ),
        # The US indexes (Issues #547, #681): /api/candidates' overnight_us, closes
        # up to T - 1; the dashboard has none since #681.
        ("dashboard", "market_overview.foreign_indices", None),
        (
            "candidates",
            "overnight_us.indexes[].symbol",
            list(US_INDEX_SYMBOLS),
        ),
        (
            "candidates",
            "overnight_us.indexes[].trading_date",
            [SERIES["SPX"][-1]["day"].isoformat()] * len(US_INDEX_SYMBOLS),
        ),
        # The list of T (Friday) is read before Monday's open: its US session is
        # T's, which the fixture does not have (the closes end at T - 1).
        (f"candidates?date={D}", "overnight_us.reference_date", "2026-10-19"),
        (f"candidates?date={D}", "overnight_us.expected_date", D),
        (
            f"candidates?date={D}",
            "overnight_us.indexes[].freshness",
            ["stale"] * len(US_INDEX_SYMBOLS),
        ),
        # 費半 on the semiconductor rows (9101, 9201), not on 9103's (computer).
        ("candidates", "items[].overnight_us_links", [["SOX"], [], ["SOX"]]),
        # The market page's index table (Issues #564, #681): the three Taiwan rows.
        ("dashboard", "market_overview.indexes[].key", ["taiex", "tpex", "tx"]),
        ("dashboard", "market_overview.indexes[].status", ["available"] * 3),
        # TX ends at T - 1 (#861): its row is stale, so T16 checks a two-line row.
        (
            "dashboard",
            "market_overview.indexes[].freshness",
            ["latest", "latest", "stale"],
        ),
        (
            "dashboard",
            "market_overview.indexes.2.trading_date",
            SESSIONS[-2].isoformat(),
        ),
        ("stocks/US/SPX/bars?interval=day&limit=250", "bars", len(SERIES["SPX"])),
        ("stocks/US/SPX/bars?interval=day&limit=250", "sources", ["fred_close"]),
        ("themes?board=industry&limit=5", "meta.trading_date", D),
        ("themes?board=industry&limit=5", "items", 2),
        ("themes?board=industry&limit=5", "items.0.theme_id", TOP_THEME),
        ("themes?board=industry&limit=5", "items.0.display_name", "半導體"),
        ("candidates", "status", "success"),
        ("candidates", "trading_date", D),
        ("candidates", "candidate_count", 3),
        ("candidates", "items[].instrument.symbol", ["9101", "9103", "9201"]),
        ("candidates", "items[].llm_note.status", ["done", "done", "done"]),
        ("candidates", "items[].open_plan_id", [1, None, None]),  # plan 1
        # The 08:20 pre-open check of T's list (Issue #755): 9101 has one overnight
        # news (news 1, collected after the list), the other two none.
        ("candidates", "preopen_check.status", "checked"),
        ("candidates", "preopen_check.checked_at", "2026-10-19T00:20:00+00:00"),
        ("candidates", "preopen_check.instruments_with_news", 1),
        ("candidates", "items[].preopen_news.count", [1, 0, 0]),
        ("candidates", "items.0.preopen_news.items[].direction", ["positive"]),
        # The rows' sparklines (Issue 653): the last 30 TAIEX sessions to D, old
        # to new, and each stock's stored close on them (no fixture gap).
        (
            "candidates",
            "items.0.recent_closes.dates",
            [row["day"].isoformat() for row in SERIES["TAIEX"][-30:]],
        ),
        (
            "candidates",
            "items[].recent_closes.closes",
            [
                [row["close"] for row in SERIES[symbol][-30:]]
                for symbol in ("9101", "9103", "9201")
            ],
        ),
        ("news/1", "ai.status", "done"),
        ("news/5", "ai.status", "done"),
        ("news/6", "ai", None),
        # 主流族群前 20 (Issue 769): the stored run of T (_mainstream_run_rows); W and
        # G are app.mainstream's, three groups chosen (the packaging theme is a copy
        # of the semiconductor members and is skipped), names by rank.
        ("mainstream", "status", "computed"),
        ("mainstream", "trading_date", D),
        ("mainstream", "window", 240),
        ("mainstream", "group_count", 5),
        (
            "mainstream",
            "groups[].name",
            [
                INDUSTRY_DISPLAY_ZH["Semiconductor"],
                "示範 AI 伺服器",
                INDUSTRY_DISPLAY_ZH["Computer and Peripherals"],
            ],
        ),
        (
            "mainstream",
            "items[].instrument.symbol",
            ["9101", "9103", "9201", "9102", "9202", "9203"],
        ),
        # The three today-list stocks carry their rank there; the rest none.
        ("mainstream", "items[].today_list.rank", [1, 2, 3, None, None, None]),
        (
            "mainstream",
            "items.1.groups[].name",
            ["示範 AI 伺服器", INDUSTRY_DISPLAY_ZH["Computer and Peripherals"]],
        ),
        # 接近年高前 20 (Issue 882): the stored run of T (_h2_run_rows), the seven
        # universe members by high_gap_240, 9204's null value last (H2_MISSING).
        ("h2", "status", "computed"),
        ("h2", "trading_date", D),
        ("h2", "window", 240),
        ("h2", "universe_count", 7),
        (
            "h2",
            "items[].instrument.symbol",
            ["9101", "9201", "9103", "9102", "9202", "9203", "9204"],
        ),
        ("h2", "items.6.high_gap_240", None),
        ("h2", "items[].today_list.rank", [1, 3, 2, None, None, None, None]),
        # The page's close, change and sparkline are read at request time (#882).
        ("h2", "items.0.market.change_status", "known"),
        ("h2", "items.0.recent_closes.closes", 30),
        # 近 60 日入選過 (#1021): T's list and the two earlier ones (_earlier_lists); /api/h2
        # is the same without recent_picks.
        ("strategy-lists/h2", "recent_picks.days", 3),
        ("strategy-lists/h2", "recent_picks.since", EARLIER_LIST_DAYS[0].isoformat()),
        (
            "strategy-lists/h2",
            "recent_picks.items[].instrument.symbol",
            ["9101", "9201", "9206", "9102", "9103", "9202", "9203", "9204"],
        ),
        (
            "strategy-lists/h2",
            "recent_picks.items[].count",
            [3, 2, 2, 1, 1, 1, 1, 1],
        ),
        (
            "strategy-lists/h2",
            "recent_picks.items[].today_rank",
            [1, 2, None, 4, 3, 5, 6, 7],
        ),
        # 盈餘殖利率前 20 (#1019): the stored run of T (_x4_run_rows), the four passing
        # members by eps_yield_raw (X4_PLAN); fewer than 20, nothing fills it.
        ("strategy-lists/x4", "status", "computed"),
        ("strategy-lists/x4", "zero_reason", None),
        ("strategy-lists/x4", "trading_date", D),
        ("strategy-lists/x4", "universe_count", 7),
        ("strategy-lists/x4", "item_count", 4),
        (
            "strategy-lists/x4",
            "items[].instrument.symbol",
            ["9201", "9202", "9103", "9101"],
        ),
        ("strategy-lists/x4", "items[].today_list.rank", [3, None, 2, 1]),
        # 近 60 日入選過 (#1021): T's list and the two earlier ones (_earlier_lists).
        ("strategy-lists/x4", "recent_picks.days", 3),
        (
            "strategy-lists/x4",
            "recent_picks.items[].instrument.symbol",
            ["9201", "9202", "9102", "9101", "9103"],
        ),
        ("strategy-lists/x4", "recent_picks.items[].count", [3, 2, 2, 1, 1]),
        ("strategy-lists/x4", "recent_picks.items[].today_rank", [1, 2, None, 4, 3]),
        (
            "strategy-lists/x4",
            "items[].revenue_month",
            ["2026-10", "2026-10", "2026-09", "2026-10"],
        ),
        ("strategy-lists/x4", "items.1.quarter_eps.quarter", "2026Q3"),
        ("strategy-lists/x4", "items.1.quarter_eps.year_before_eps", -0.5),
        ("strategy-lists/x4", "items.0.market.change_status", "known"),
        ("strategy-lists/x4", "items.0.recent_closes.closes", 30),
    ],
    "news": [
        ("news?category=domestic&limit=20", "items", 4),
        (
            "news?category=domestic&limit=20",
            "items[].ai.status",
            ["done", "done", None, "done"],
        ),
        ("news?category=international&limit=20", "items", 2),
        ("news?category=international&limit=20", "items[].ai.status", ["done", "done"]),
        ("news?source_kind=official_disclosure&limit=20", "items", 1),
        (
            "news?source_kind=official_disclosure&limit=20",
            "items.0.source_name",
            "MOPS",
        ),
        ("news/1", "ai.model", LLM_MODEL),
        ("news/1", "ai.prompt_version", NEWS_PROMPT_VERSION),
        # #676: a news_v3 result stands for news_v4 and keeps its stored
        # themes in the API (no page shows them); news_v4 asks for none.
        ("news/1", "ai.theme_candidates[].theme", ["示範車用晶片"]),
        ("news/2", "ai.prompt_version", NEWS_LLM_VERSION),
        ("news/2", "ai.theme_candidates", []),
        # llm_run_at is stored naive UTC; the API states the zone (#234).
        ("news/1", "ai.generated_at", f"{D}T03:01:00+00:00"),
        # The emerging candidate is named from the roster, never left without a name (#512).
        ("news/2", "ai.symbol_candidates[].name", ["示範電腦", "示範興櫃"]),
        ("news/2", "ai.symbol_candidates[].listing", ["listed", "emerging"]),
        ("news/2", "ai.hidden_symbol_candidates", []),
    ],
    "themes": [
        ("themes?board=industry&limit=100", "meta.total", 2),
        (
            "themes?board=industry&limit=100",
            "items[].display_name",
            ["半導體", "電腦及週邊"],
        ),
        ("themes?board=theme&limit=100", "meta.total", 2),
        ("themes?board=theme&limit=100", "meta.trading_date", D),
        (
            "themes?board=theme&limit=100",
            "items[].display_name",
            ["示範 AI 伺服器", "示範先進封裝"],
        ),
        # The 熱度 tab (#1017): the hand-set rows of T (HEAT_PLAN).
        ("theme-heat", "meta.trading_date", D),
        ("theme-heat", "meta.news_status", "available"),
        ("theme-heat", "meta.not_a_signal", "不是買賣訊號"),
        ("theme-heat", "items[].theme_id", [AI_SERVER_ID, PACKAGING_ID]),
        ("theme-heat", "items[].heat", [0.82, 0.18]),
        ("theme-heat", "items[].components.institutional_ratio", [1.0, None]),
        (f"themes/{TOP_THEME}", "members_total", 3),
        # The delisted 9205 and the moved 9206 left these groups (LIFECYCLE).
        (f"themes/{BIOTECH_ID}", "members_total", 1),
        (f"themes/{COMPUTER_ID}", "members_total", 3),
        (f"themes/{TOP_THEME}", "trend", 5),
        (
            f"themes/{TOP_THEME}/members?page=1&page_size=30&sort=turnover",
            "meta.total",
            3,
        ),
        # By turnover on T, largest first (#280).
        (
            f"themes/{TOP_THEME}/members?page=1&page_size=30&sort=turnover",
            "items[].symbol",
            ["9101", "9102", "9201"],
        ),
        (
            f"themes/{TOP_THEME}/members?page=1&page_size=30&sort=turnover",
            "items[].candidate_rank",
            [1, None, 3],
        ),
        # The held 9102 is near a breakout (the action list's tier 3 rule, #277-B).
        (
            f"themes/{TOP_THEME}/members?page=1&page_size=30&sort=turnover",
            "items[].near",
            [False, True, False],
        ),
    ],
    "stocks": [
        ("stocks?page=1&page_size=30", "meta.total", 8),
        ("stocks?page=1&page_size=30", "items", 8),
        # Stocks before the ETF, each by symbol whatever the exchange (#602).
        (
            "stocks?page=1&page_size=30",
            "items[].instrument.symbol",
            ["9101", "9102", "9103", "9201", "9202", "9203", "9204", "00990"],
        ),
        (
            "stocks?page=1&page_size=30&sort=symbol",
            "items[].instrument.symbol",
            ["00990", "9101", "9102", "9103", "9201", "9202", "9203", "9204"],
        ),
        # Neither lifecycle stock is a current instrument; their history stays.
        (
            "stocks?q=920&page=1&page_size=30",
            "items[].instrument.symbol",
            ["9201", "9202", "9203", "9204"],
        ),
        (f"stocks/TPEx/{DELISTED}", "instrument.status", "delisted"),
        (f"stocks/TPEx/{TRANSFERRED}", "instrument.status", "transferred"),
        (
            f"stocks/TPEx/{DELISTED}/bars?interval=day&limit=250",
            "bars.-1.date",
            LIFECYCLE[DELISTED][1].isoformat(),
        ),
        (f"stocks/{E}/{S}", "chips", 25),
        # Q3 is published after the cutoff (T, the latest bar) and stays out (#528).
        (f"stocks/{E}/{S}", "fundamentals[].fiscal_period", ["Q2", "Q1"]),
        (f"stocks/{E}/{S}", "fundamentals[].revenue", [12_345_678.0, None]),
        ("stocks/{}/{}".format(*NO_DATA_STOCK), "fundamentals", 0),
        # October's deadline is after the cutoff (T) and stays out (#530).
        (
            f"stocks/{E}/{S}",
            "monthly_revenues[].revenue_month",
            ["2026-09", "2026-08", "2026-07"],
        ),
        (f"stocks/{E}/{S}", "monthly_revenues[].yoy", [15.578, -3.255, None]),
        ("stocks/{}/{}".format(*NO_DATA_STOCK), "monthly_revenues", 0),
        # News rows ship on include=news only; the page reads /news (#601).
        (f"stocks/{E}/{S}?include=news", "news", 1),
        (f"stocks/{E}/{S}", "candidate.rank", 1),
        (f"stocks/{E}/{S}", "candidate.open_plan_id", 1),
        # The strategy board (#274): signal levels for the breakout, strategy_levels for the pullback.
        (f"stocks/{E}/{S}", "strategy_board.as_of", D),
        (f"stocks/{E}/{S}", "strategy_board.candidate.rank", 1),
        (
            f"stocks/{E}/{S}",
            "strategy_board.strategies[].status",
            ["conditional", "observation"],
        ),
        (
            f"stocks/{E}/{S}",
            "strategy_board.strategies[].levels.kind",
            ["actionable", "observation"],
        ),
        (
            "stocks/{}/{}".format(*NO_DATA_STOCK),
            "strategy_board.strategies[].status",
            ["data_incomplete", "data_incomplete"],
        ),
        (f"stocks/{E}/{S}", "decision_summary.action_state", "conditional_entry"),
        (f"stocks/{E}/{S}/bars?interval=day&limit=250", "bars", SESSION_COUNT),
        (f"stocks/{E}/{S}/bars?interval=day&limit=250", "bars.-1.date", D),
        (f"stocks/{E}/{S}/bars?interval=day&limit=250", "bars.-1.reasons", {}),
        (f"news?symbol={S}&limit=50", "items", 1),
        # The no-data case: no institutional or margin rows.
        ("stocks/{}/{}".format(*NO_DATA_STOCK), "chips", 0),
        (
            "stocks/{}/{}".format(*NO_DATA_STOCK),
            "decision_summary.action_state",
            "data_insufficient",
        ),
    ],
    "actions": [
        # action_tier_v1 (#278): the held 9102, then the three candidates by rank, then
        # the two observations near a breakout (tier 3, #277-B) by price gap; the
        # default view hides the ETF's conditional breakout.
        ("actions?limit=20", "meta.total", 6),
        (
            "actions?limit=20",
            "items[].instrument.symbol",
            ["9102", "9101", "9103", "9201", "9202", "9203"],
        ),
        ("actions?limit=20", "items[].tier", [0, 1, 1, 1, 3, 3]),
        ("actions?limit=20", "items[].candidate.rank", [None, 1, 2, 3, None, None]),
        (
            "actions?limit=20",
            "items[].nearness.near",
            [None, None, None, None, True, True],
        ),
        ("actions?limit=20", "items.4.nearness.strategy", "breakout_v3"),
        ("actions?limit=20", "items.4.nearness.unmet[].short_label", ["價格", "量能"]),
        (
            "actions?limit=20",
            "items.4.nearness.met_short_labels",
            ["族群", "法人", "融資"],
        ),
        ("actions?limit=20", "summary.held", 1),
        ("actions?limit=20", "summary.tier_version", "action_tier_v1"),
        ("actions?limit=20", "summary.tiers[].shown", [1, 3, 0, 2, 0, 0]),
        (
            "actions?limit=20",
            "summary.hidden",
            {"etf": 1, "observation": 0, "data_insufficient": 0},
        ),
        ("actions?limit=20&view=all&include_etf=true", "meta.total", 7),
        # A tier's first rows (the page's preview of a tier missing from page 1)
        # and every holding (A8 drops held candidates).
        ("actions?tier=1&limit=5", "items[].candidate.rank", [1, 2, 3]),
        ("actions?tier=0&limit=100", "items[].instrument.symbol", ["9102"]),
        ("portfolio?page=1&page_size=20", "pagination.total", 1),
        ("portfolio?page=1&page_size=20", "items", 1),
        (f"actions/{E}/{S}", "decision_summary.action_state", "conditional_entry"),
        # Open plans by plan date; ended ones by the date they ended (#253).
        (OPEN_PLANS, "pagination.total", 2),
        (OPEN_PLANS, "items[].id", [1, 2]),
        (OPEN_PLANS, "items[].status", ["pending", "triggered"]),
        (CLOSED_PLANS, "items[].id", [3, 6, 4, 5]),
        (
            CLOSED_PLANS,
            "items[].status",
            ["target_hit", "cancelled", "expired", "invalidated"],
        ),
        (CLOSED_PLANS, "items.0.result_return", TARGET_PLAN["result_return"]),
        ("tracking/plans/3", "sessions", TARGET_PLAN["sessions_observed"]),
    ],
}


def resolve(payload: Any, path: str) -> Any:
    """The value at ``path`` (see EXPECTED); None when a step is missing."""

    if not path:
        return payload
    head, _, rest = path.partition(".")
    mapped = head.endswith("[]")
    key = head[:-2] if mapped else head
    if isinstance(payload, list):
        try:
            payload = payload[int(key)]
        except (ValueError, IndexError):
            return None
    elif isinstance(payload, dict):
        payload = payload.get(key)
    else:
        return None
    if mapped:
        return (
            [resolve(item, rest) for item in payload]
            if isinstance(payload, list)
            else None
        )
    return resolve(payload, rest)


def actual_for(payload: Any, path: str, expected: Any) -> Any:
    """What ``expected`` is compared with: a list's length when an int is expected."""

    value = resolve(payload, path)
    if isinstance(value, list) and type(expected) is int:
        return len(value)
    return value
