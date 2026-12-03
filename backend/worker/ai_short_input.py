"""The input of the AI short list ``ai_short_v1`` (Issue #1231, docs/spec/ai_short.md).

The same snapshot as the hold list in all but the stocks: nothing after D 08:15
(``premarket_input.cutoff``); the overnight news and ``market_news``, TAIEX,
the four US indexes and the TX day and night sessions are read by
``premarket_input``'s own functions, so they are what ``premarket_v1`` and the
hold list get.  The stocks are the short pool's (``short_pool_v1``, #1229), not
the candidate pool's:

- **Pool**: the list date's short pool run of the evening, with its morning
  run when that was computed by the time the snapshot is made (``morning``),
  else the evening alone (``evening``).  Only ``SHORT_POOL_VERSIONS`` are read
  (docs/spec/short_pool.md 共用表的讀取規則).  Without an evening run there is
  no stand-in pool: ``pool_phase`` is ``none`` and no stock is given (the job
  records ``failed reason=no_short_pool`` and makes no call).
- **Each stock**: its pool sources, the list date's prices and volume with the
  volume ratio (``premarket_input.price_object``), five days of institutional
  and margin changes (``chips_object``) with the list date's margin and short
  balances (``short_balance``, #1223 Q6 A), its industries and themes, each
  theme's heat and rank on T and SESSIONS_BACK TAIEX sessions before
  (``theme_heat``), its overnight news, and the price facts ``level_facts`` of
  ``ai_list_facts_v1`` (moving averages, 20- and 60-day highs and lows, ATR,
  D's limits and tick; the facts ``ai_list_v1``'s level checks read, #1223 Q7 A).
  ``on_today_list`` says whether the rule list of T has it; no rule levels.
- **Horizon** (``horizon``): the list expires at the close of D's
  HORIZON_SESSIONS-th trading day (D the first), ``end`` on the stored calendar.
- **Input gaps** (``input_gaps``): what is not given, as facts (ADR, securities
  lending and day trading are not collected, #1223 Q5 A, Q6 A), and a heat run
  T or the earlier session does not have.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.candidate_pool import CandidatePoolDataError, index_sessions, stored_run
from app.candidate_pool import EVENING as POOL_EVENING
from app.candidate_pool import MORNING as POOL_MORNING
from app.candidate_runs import read_run
from app.models import ChipSnapshot, DailyCandidate, Instrument, ThemeGroup
from app.short_pool import SHORT_POOL_VERSIONS

from . import premarket_input as pi
from .ai_list_input import FACT_VERSION, _theme_heat, level_facts
from .ai_list_reading import valid_until
from .premarket_input import Snapshot, StockMeta

HORIZON_SESSIONS = 5
# The earlier heat rank given beside T's: as the short pool's theme_rising
# (``theme_rising_sessions``, 5 TAIEX sessions back).
SESSIONS_BACK = 5
NO_POOL = "none"
NOT_GIVEN = (
    {"item": "adr", "text": "個股 ADR：未收集，未提供"},
    {"item": "securities_lending", "text": "借券：未收集，未提供"},
    {"item": "day_trading", "text": "當沖：未收集，未提供"},
)


def _pool_run(db: Session, list_date: date, phase: str, assembled_at: datetime):
    run = stored_run(db, list_date, phase, SHORT_POOL_VERSIONS)
    if run is None or run.computed_at is None or run.computed_at > assembled_at:
        return None
    return run


def select_short_pool(
    db: Session, list_date: date, assembled_at: datetime
) -> tuple[str, list[pi.PoolStock], dict[str, Any]]:
    """(pool_phase, stocks, pool summary) of the list date's short pool."""

    evening = _pool_run(db, list_date, POOL_EVENING, assembled_at)
    if evening is None:
        return NO_POOL, [], {"version": SHORT_POOL_VERSIONS[0], "status": "no_run"}
    morning = _pool_run(db, list_date, POOL_MORNING, assembled_at)
    runs = [evening] + ([morning] if morning is not None else [])
    return (
        pi.MORNING if morning is not None else pi.EVENING,
        pi.candidate_pool_stocks(db, runs),
        {
            "version": evening.version,
            "evening_run_id": evening.id,
            "morning_run_id": morning.id if morning is not None else None,
            "cap": sum(run.cap for run in runs),
        },
    )


def balances(db: Session, instrument_id: int, list_date: date) -> dict[str, Any]:
    """The latest margin and short balances on or before LIST_DATE (as stored)."""

    row = db.scalar(
        select(ChipSnapshot)
        .where(
            ChipSnapshot.instrument_id == instrument_id,
            ChipSnapshot.trading_date <= list_date,
        )
        .order_by(desc(ChipSnapshot.trading_date))
        .limit(1)
    )
    if row is None:
        return {}
    return {
        "margin_balance": row.margin_balance,
        "short_balance": row.short_balance,
        "balance_as_of": row.trading_date.isoformat(),
    }


def _prior_session(db: Session, list_date: date) -> date | None:
    try:
        sessions = index_sessions(db, list_date, SESSIONS_BACK + 1)
    except CandidatePoolDataError:  # no TAIEX bar on T: no earlier rank
        return None
    if len(sessions) <= SESSIONS_BACK:
        return None
    return sessions[0][0]


def build(
    db: Session, session_date: date, list_date: date, assembled_at: datetime
) -> Snapshot:
    """The short list's snapshot of SESSION_DATE (UTC-naive ``assembled_at``)."""

    until = pi.cutoff(session_date)
    news = pi.overnight_news(db, list_date, until)
    stock_news = pi.news_by_stock(db, news)
    run = read_run(db, list_date)
    listed = (
        {
            row.instrument_id: row
            for row in db.scalars(
                select(DailyCandidate).where(DailyCandidate.candidate_run_id == run.id)
            )
        }
        if run is not None
        else {}
    )
    phase, pool, pool_summary = select_short_pool(db, list_date, assembled_at)
    groups = pi.groups_of(db, [stock.instrument.id for stock in pool], list_date)
    heat_status, heat = _theme_heat(db, list_date)
    prior_day = _prior_session(db, list_date)
    if prior_day is not None:
        prior_status, prior_heat = _theme_heat(db, prior_day)
    else:
        prior_status, prior_heat = {"status": "history_short"}, {}
    picked_market = pi.market_news(news)
    news_ids = {entry.item.id for entry in picked_market}
    candidates: list[dict[str, Any]] = []
    metas: list[StockMeta] = []
    symbols: set[str] = set()
    for stock in pool:
        instrument = stock.instrument
        if instrument.symbol in symbols:
            continue
        symbols.add(instrument.symbol)
        own_news = stock_news.get(instrument.id, [])[: pi.STOCK_NEWS_LIMIT]
        news_ids |= {entry.item.id for entry in own_news}
        row = listed.get(instrument.id)
        chips = pi.chips_object(db, instrument.id, list_date)
        if chips.get("status") != "missing":
            chips.update(balances(db, instrument.id, list_date))
        own_groups = groups.get(instrument.id, [])
        themes = []
        for group in own_groups:
            score = heat.get(group["group_id"])
            if score is None:
                continue
            before = prior_heat.get(group["group_id"])
            themes.append(
                {
                    "group_id": group["group_id"],
                    "rank": score.rank,
                    "heat": None if score.heat is None else round(score.heat, 4),
                    "prior_rank": before.rank if before is not None else None,
                    "rank_gain": before.rank - score.rank
                    if before is not None
                    else None,
                }
            )
        item: dict[str, Any] = {
            "symbol": instrument.symbol,
            "exchange": instrument.exchange,
            "name": instrument.name,
            "pool_sources": list(stock.sources),
            "on_today_list": row is not None,
            "price": pi.price_object(pi._bars(db, instrument.id, list_date), list_date),
            "chips": chips,
            "groups": own_groups,
            "theme_heat": sorted(themes, key=lambda theme: theme["rank"]),
            "news": [pi.news_object(entry) for entry in own_news],
            "level_facts": level_facts(
                db,
                db.get(Instrument, instrument.id),
                list_date,
                session_date,
                FACT_VERSION,
            ),
        }
        candidates.append(item)
        metas.append(
            StockMeta(
                instrument_id=instrument.id,
                symbol=instrument.symbol,
                position=len(metas) + 1,
                on_today_list=row is not None,
                daily_candidate_id=row.id if row is not None else None,
                pool_item_id=stock.pool_item_id,
                pool_sources=list(stock.sources),
                levels=None,
            )
        )
    group_names: dict[str, str] = {}
    for item in candidates:
        for group in item["groups"]:
            group_names[group["group_id"]] = group["name"]
    theme_ids = {
        str(theme)
        for entry in picked_market
        for theme in entry.item.theme_ids_json or []
    } - set(group_names)
    if theme_ids:
        for group in db.scalars(
            select(ThemeGroup).where(ThemeGroup.id.in_(sorted(theme_ids)))
        ):
            group_names[group.id] = group.display_name_zh or group.name
    heat_lists = {
        "theme_heat": heat_status,
        "theme_heat_prior": {
            **prior_status,
            "date": prior_day.isoformat() if prior_day else None,
        },
    }
    gaps = [dict(gap) for gap in NOT_GIVEN]
    if heat_status["status"] != "available":
        gaps.append(
            {
                "item": "theme_heat",
                "text": f"題材熱度：名單日 {list_date.isoformat()} 無資料",
            }
        )
    elif prior_status["status"] != "available":
        gaps.append(
            {
                "item": "theme_heat_prior",
                "text": f"題材熱度名次變化：{SESSIONS_BACK} 個交易日前無熱度資料",
            }
        )
    payload = {
        "session_date": session_date.isoformat(),
        "list_date": list_date.isoformat(),
        "cutoff_taipei": (
            f"{session_date.isoformat()} {pi.CUTOFF[0]:02d}:{pi.CUTOFF[1]:02d}"
        ),
        "horizon": {
            "sessions": HORIZON_SESSIONS,
            "end": valid_until(db, session_date, HORIZON_SESSIONS).isoformat(),
        },
        "pool": {
            "phase": phase,
            "count": len(candidates),
            "today_list_count": sum(1 for item in candidates if item["on_today_list"]),
            "today_list_run_id": run.id if run is not None else None,
            **pool_summary,
        },
        "taiex": pi.taiex_object(db, list_date),
        "us_indices": pi.us_object(db, session_date, until),
        "tx_futures": {
            "day": pi.tx_day_object(db, list_date),
            "night": pi.tx_night_object(db, session_date, assembled_at),
        },
        "overnight_news_stats": pi.news_stats(news),
        "market_news": [pi.news_object(entry) for entry in picked_market],
        "groups": dict(sorted(group_names.items())),
        "heat_lists": heat_lists,
        "level_facts_version": FACT_VERSION,
        "input_gaps": gaps,
        "candidates": candidates,
    }
    return Snapshot(
        session_date=session_date,
        list_date=list_date,
        cutoff_at=until,
        pool_phase=phase,
        payload=payload,
        stocks=metas,
        news_ids=news_ids,
    )
