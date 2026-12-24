"""Columns and sorts of the theme member table (#280, UI_COPY_SPEC §8.5).

Read-only: the change uses the candidate ``market`` rule
(``market_change.adjacent_change``), the relative returns are the day's group
score ``member_returns``, and the badges read the day's candidate list and
complete conditional signals. A member whose latest bar is older than
``as_of`` keeps that bar but gets no change or turnover for ``as_of``.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from datetime import date
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.orm import Session, aliased

from .decision import near_instrument_ids
from .candidate_runs import read_run as read_candidate_run
from .coverage import verified_taiex_sessions
from .market_change import adjacent_change, previous_bar_key
from .models import (
    DailyCandidate,
    GroupDailyScore,
    Instrument,
    MarketBar,
    Signal,
    StrategyVersion,
)
from .signal_versions import readable_signal

# Descending by value, null last, then by symbol. ``name`` and ``symbol`` sort
# ascending; ``symbol`` keeps the exchange first as before #280.
VALUE_SORTS = {
    "turnover": lambda item: item["turnover"],
    "change_pct": lambda item: item["change_pct"],
    "return_5d": lambda item: item["excess_return_5d"],
    "return_20d": lambda item: item["excess_return_20d"],
    "price": lambda item: (item["latest_bar"] or {}).get("close"),
}


def _finite(value: Any) -> float | None:
    if type(value) not in (int, float):
        return None
    return float(value) if math.isfinite(value) else None


def _member_returns(
    score: GroupDailyScore | None, as_of: date | None
) -> dict[int, dict[str, Any]]:
    """The day's ``member_returns`` rows keyed by instrument id."""

    if score is None or as_of is None or score.trading_date != as_of:
        return {}
    details = score.details_json if isinstance(score.details_json, dict) else {}
    rows = details.get("member_returns")
    if details.get("member_return_identity_version") != "instrument-id-v1":
        return {}
    if not isinstance(rows, list):
        return {}
    return {
        row["instrument_id"]: row
        for row in rows
        if isinstance(row, dict) and type(row.get("instrument_id")) is int
    }


def latest_bars(
    db: Session, instrument_ids: Iterable[int], day: date
) -> dict[int, MarketBar]:
    """Each instrument's newest bar on or before ``day``, in one statement (#1866)."""

    newest = aliased(MarketBar)
    newest_id = (
        select(newest.id)
        .where(newest.instrument_id == Instrument.id, newest.trading_date <= day)
        .order_by(desc(newest.trading_date), desc(newest.id))
        .limit(1)
        .correlate(Instrument)
        .scalar_subquery()
    )
    bars = db.scalars(
        select(MarketBar)
        .select_from(Instrument)
        .join(MarketBar, MarketBar.id == newest_id)
        .where(Instrument.id.in_(list(instrument_ids)))
    )
    return {bar.instrument_id: bar for bar in bars}


def _sessions_with_previous_bars(
    db: Session, as_of: date | None, ids: list[int]
) -> dict[Any, Any]:
    """``adjacent_change``'s cache: the last two sessions and every member's bar of the first."""

    if as_of is None or not ids:
        return {}
    days = verified_taiex_sessions(db, end_date=as_of, limit=2)
    sessions: dict[Any, Any] = {as_of: days}
    if len(days) == 2 and days[-1] == as_of:
        sessions.update({previous_bar_key(item_id, days[0]): None for item_id in ids})
        for bar in db.scalars(
            select(MarketBar).where(
                MarketBar.instrument_id.in_(ids), MarketBar.trading_date == days[0]
            )
        ):
            sessions[previous_bar_key(bar.instrument_id, days[0])] = bar
    return sessions


def member_context(
    db: Session,
    as_of: date | None,
    score: GroupDailyScore | None,
    instrument_ids: Iterable[int],
) -> dict[str, Any]:
    ids = list(instrument_ids)
    ranks: dict[int, int] = {}
    conditional: set[int] = set()
    near: set[int] = set()
    if as_of is not None and ids:
        run = read_candidate_run(db, as_of)
        if run is not None:
            ranks = dict(
                db.execute(
                    select(DailyCandidate.instrument_id, DailyCandidate.rank).where(
                        DailyCandidate.candidate_run_id == run.id,
                        DailyCandidate.instrument_id.in_(ids),
                    )
                ).all()
            )
        # Same rule as the action center's conditional bucket (decision.py).
        conditional = set(
            db.scalars(
                select(Signal.instrument_id)
                .join(StrategyVersion, StrategyVersion.id == Signal.strategy_version_id)
                .where(
                    Signal.instrument_id.in_(ids),
                    Signal.signal_date == as_of,
                    # concat("") keeps SQLite off the status index, as in decision._tier_signals (#1866).
                    Signal.status.concat("") == "conditional",
                    Signal.data_quality == "complete",
                    readable_signal(),
                )
            ).all()
        )
        # The action list's tier 3 rule (接近成立, #277-B).
        near = near_instrument_ids(db, as_of, ids)
    return {
        "as_of": as_of,
        "returns": _member_returns(score, as_of),
        "ranks": ranks,
        "conditional": conditional,
        "near": near,
        # One TAIEX session lookup and one read of the previous bars for the whole table.
        "sessions": _sessions_with_previous_bars(db, as_of, ids),
    }


def member_columns(
    db: Session,
    instrument: Instrument,
    latest_bar: MarketBar | None,
    context: dict[str, Any],
) -> dict[str, Any]:
    as_of = context["as_of"]
    bar = (
        latest_bar
        if latest_bar is not None
        and as_of is not None
        and latest_bar.trading_date == as_of
        else None
    )
    if as_of is not None:
        market = adjacent_change(
            db,
            instrument.id,
            as_of,
            bar,
            context["sessions"],
            listing_date=instrument.listing_date,
        )
    else:
        market = {"change": None, "change_pct": None, "change_status": "missing"}
    turnover_status = bar.turnover_status if bar is not None else "missing"
    row = context["returns"].get(instrument.id)
    if row is not None and (
        row.get("exchange") != instrument.exchange
        or row.get("symbol") != instrument.symbol
    ):
        row = None
    return {
        "change": market["change"],
        "change_pct": market["change_pct"],
        "change_status": market["change_status"],
        # Only a source-stated amount is a value; 0 with another status is not.
        "turnover": _finite(bar.turnover)
        if bar is not None and turnover_status == "available"
        else None,
        "turnover_status": turnover_status,
        "excess_return_5d": _finite(row.get("excess_return_5d")) if row else None,
        "excess_return_20d": _finite(row.get("excess_return_20d")) if row else None,
        "candidate_rank": context["ranks"].get(instrument.id),
        "conditional": instrument.id in context["conditional"],
        "near": instrument.id in context["near"],
    }


def sort_members(members: list[dict[str, Any]], sort: str) -> None:
    value = VALUE_SORTS.get(sort)
    if value is not None:
        members.sort(
            key=lambda item: (
                value(item) is None,
                -(value(item) or 0),
                item["symbol"],
                item["exchange"],
            )
        )
    elif sort == "name":
        members.sort(key=lambda item: (item["name"], item["symbol"]))
    else:
        members.sort(key=lambda item: (item["exchange"], item["symbol"]))
