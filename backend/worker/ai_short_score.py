"""Scoring the stored AI short list readings after the close (Issue #1233).

The ``ai_short_score`` step of ``worker.cli daily`` (after
``ai_list_open_check``, non-blocking) and ``worker.cli ai-short-score``.  Every
``done`` short reading (``list_kind=short``) of ``ai_list_readings`` gets,
under ``app.ai_short_score.SCORE_VERSION`` (docs/spec/ai_short.md 對答案), in
the hold list's table ``ai_list_scores``:

* ``stock``: each pick's D-open hold (``t1``, ``t3``, ``t5``) with its excess
  over both populations, its 今日不適用 check, and at ``t5`` its
  ``tracking_v2`` result on the AI's checked levels over at most 5 sessions;
* ``overall``: the list against the market population, the 5,000-lot
  universe and the short pool it read (``t1``, ``t3``, ``t5``).

The sessions, closures, market population and the pick's open check are
``worker.premarket_score``'s and ``worker.ai_list_score``'s own functions,
called and not changed.  A horizon is written once its last session is stored
(up to the target date) and never again; nothing after the target date is read.
"""

from __future__ import annotations

import sys
import time
from datetime import date, datetime
from typing import Any, Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session, defer

from app import ai_list_score as hold
from app import ai_short_score as score
from app import premarket_score as v1
from app.candidate_pool import (
    CandidatePoolDataError,
    PoolConfig,
    index_sessions,
    liquid_ids,
)
from app.clock import utcnow
from app.models import AiListPick, AiListReading, AiListScore, Instrument, MarketBar
from app.premarket_ai import DONE
from app.tracking import TRACKING_RULES_V2, TrackBar, settle, track_path
from worker import pipeline
from worker import premarket_score as pm
from worker.ai_list_reading import SHORT
from worker.ai_list_score import _d_open

# A reading is finished once its longest horizon's overall row is written
# (with its stock rows, or alone on a confirmed closure).
FINISHED = frozenset(
    {
        (
            score.OVERALL,
            score.OVERALL,
            max(score.STOCK_HORIZONS, key=score.STOCK_HORIZONS.get),
        )
    }
)
UNIVERSE_CONFIG = PoolConfig(
    min_average_lots=score.UNIVERSE_MIN_AVERAGE_LOTS,
    liquidity_days=score.UNIVERSE_SESSIONS,
)


def ai_levels(display: dict[str, Any], tracked: list[TrackBar]) -> dict[str, Any]:
    """``tracking_v2`` on the AI's checked levels over sessions 1..5, settled at 5."""

    window = tracked[: score.LEVELS_SESSIONS]
    result = (
        settle(
            track_path(hold.ai_track_levels(display), window, rules=TRACKING_RULES_V2),
            score.LEVELS_SESSIONS,
        )
        if window
        else None
    )
    settled = v1.settled(result) or {
        "status": "incomparable",
        "reason": v1.MISSING_BAR,
    }
    return score.with_time_exit(settled)


def pick_outcome(
    db: Session,
    reading: AiListReading,
    pick: AiListPick,
    sessions: list[date],
    horizon: int,
    facts: dict[str, Any],
) -> dict[str, Any]:
    """One pick at T+``horizon`` (the excess is added with the populations)."""

    _bars, tracked = pipeline._tracking_inputs(
        db,
        pick.instrument_id,
        reading.list_date,
        evaluation_cutoff=sessions[horizon - 1],
    )
    display = pick.display_levels_json
    passed = hold.levels_passed(display)
    out: dict[str, Any] = {
        "symbol": pick.symbol,
        "rank": pick.rank,
        "setup": pick.setup,
        "basis": list(pick.basis_json or []),
        "basis_primary": pick.basis_primary,
        "confidence": pick.confidence,
        "on_rule_list": pick.on_rule_list,
        "levels_passed": passed,
        "corporate_action_on_session": bool(facts.get("corporate_action_on_session")),
        "open_hold": v1.open_hold(tracked, sessions, horizon),
        "open_check": None,
    }
    if passed:
        out["open_check"] = hold.open_check(
            display, *_d_open(tracked, reading.session_date)
        )
    if horizon == score.STOCK_HORIZONS[score.LEVELS_HORIZON]:
        out["ai_levels"] = ai_levels(display, tracked) if passed else None
        out["ai_levels_reason"] = None if passed else score.LEVELS_CHECK_FAILED
    return out


def members_population(
    db: Session,
    list_date: date,
    sessions: list[date],
    horizon: int,
    instrument_ids: Iterable[int],
) -> dict[str, Any]:
    """The D-open hold of ``instrument_ids`` with a D bar not suspended, equal
    weight: ``premarket_score_v1``'s population rule on a given member set."""

    day, end = sessions[0], sessions[horizon - 1]
    results = []
    for instrument_id in sorted(set(instrument_ids)):
        _bars, tracked = pipeline._tracking_inputs(
            db, instrument_id, list_date, evaluation_cutoff=end
        )
        if not tracked or tracked[0].trading_date != day or v1.suspended(tracked[0]):
            continue
        results.append(v1.open_hold(tracked, sessions, horizon))
    out = v1.summary(results)
    out["members"] = out.pop("n")
    out["status"] = "scored"
    return out


def universe_ids(db: Session, list_date: date) -> list[int] | None:
    """The short pool's universe on the list date (None without 20 TAIEX sessions)."""

    try:
        rows = index_sessions(db, list_date, score.UNIVERSE_SESSIONS)
    except CandidatePoolDataError:
        return None
    if len(rows) < score.UNIVERSE_SESSIONS:
        return None
    return sorted(liquid_ids(db, [day for day, _close in rows], UNIVERSE_CONFIG))


def pool_ids(db: Session, candidates: Iterable[dict[str, Any]]) -> list[int]:
    """The instruments of the input's candidates, by ``(exchange, symbol)``:
    the same code on another exchange (two markets, a listing that moved) is
    another instrument and not in the pool.  A candidate without an exchange
    is not matched."""

    wanted = {
        (item.get("exchange"), item.get("symbol"))
        for item in candidates
        if item.get("exchange") and item.get("symbol")
    }
    if not wanted:
        return []
    rows = db.execute(
        select(Instrument.id, Instrument.exchange, Instrument.symbol).where(
            Instrument.symbol.in_(sorted({symbol for _exchange, symbol in wanted})),
            Instrument.instrument_type.in_(v1.POPULATION_TYPES),
        )
    )
    return sorted(
        instrument_id
        for instrument_id, exchange, symbol in rows
        if (exchange, symbol) in wanted
    )


def _no_baseline(reason: str) -> dict[str, Any]:
    return {
        "status": score.NO_DATA,
        "reason": reason,
        "members": 0,
        "comparable": 0,
        "mean": None,
    }


def _existing(db: Session, reading_id: int) -> set[tuple[str, str, str]]:
    return {
        (scope, subject, horizon)
        for scope, subject, horizon in db.execute(
            select(AiListScore.scope, AiListScore.subject, AiListScore.horizon).where(
                AiListScore.reading_id == reading_id,
                AiListScore.score_version == score.SCORE_VERSION,
            )
        )
    }


def score_reading(
    db: Session,
    reading: AiListReading,
    target: date,
    *,
    now: datetime,
    cache: dict[tuple, Any],
) -> list[AiListScore] | None:
    """The rows of one short reading that are due by ``target`` and not yet
    written.  None when the reading is already finished (nothing was read)."""

    have = _existing(db, reading.id)
    if FINISHED <= have:
        return None
    sessions = pm._sessions(db, reading.list_date, target)
    if not sessions:
        return []
    no_session = sessions[0] != reading.session_date
    if no_session and not pm._closed(db, reading.session_date):
        return []
    rows: list[AiListScore] = []

    def add(scope: str, subject: str, horizon: str, outcome, pick_id=None):
        rows.append(
            AiListScore(
                reading_id=reading.id,
                pick_id=pick_id,
                session_date=reading.session_date,
                prompt_version=reading.prompt_version,
                role=reading.role,
                scope=scope,
                subject=subject,
                horizon=horizon,
                score_version=score.SCORE_VERSION,
                outcome_json=outcome,
                computed_at=now,
            )
        )

    if no_session:
        for horizon in score.STOCK_HORIZONS:
            if (score.OVERALL, score.OVERALL, horizon) not in have:
                add(
                    score.OVERALL,
                    score.OVERALL,
                    horizon,
                    {"status": score.NO_DATA, "reason": v1.NO_SESSION},
                )
        return rows
    picks = list(
        db.scalars(
            select(AiListPick)
            .where(AiListPick.reading_id == reading.id)
            .order_by(AiListPick.rank)
        )
    )
    candidates: dict[str, dict[str, Any]] | None = None
    for horizon, length in score.STOCK_HORIZONS.items():
        wanted = [(score.STOCK, pick.symbol, horizon) for pick in picks]
        wanted.append((score.OVERALL, score.OVERALL, horizon))
        if all(key in have for key in wanted) or len(sessions) < length:
            continue
        if candidates is None:
            # input_json is deferred: read once, for the facts and the pool.
            candidates = {
                item.get("symbol"): item
                for item in (reading.input_json or {}).get("candidates") or []
            }
        day = reading.session_date
        if ("population", day, length) not in cache:
            population = pm.population(db, reading.list_date, sessions, length)
            cache[("population", day, length)] = {**population, "status": "scored"}
        if ("universe_ids", reading.list_date) not in cache:
            cache[("universe_ids", reading.list_date)] = universe_ids(
                db, reading.list_date
            )
        ids = cache[("universe_ids", reading.list_date)]
        if ("universe", day, length) not in cache:
            cache[("universe", day, length)] = (
                _no_baseline(score.NO_UNIVERSE)
                if ids is None
                else members_population(db, reading.list_date, sessions, length, ids)
            )
        members = pool_ids(db, (reading.input_json or {}).get("candidates") or [])
        baselines = {
            "population": cache[("population", day, length)],
            "universe": cache[("universe", day, length)],
            "short_pool": (
                members_population(db, reading.list_date, sessions, length, members)
                if members
                else _no_baseline(score.NO_POOL)
            ),
        }
        outcomes = []
        for pick in picks:
            facts = (candidates.get(pick.symbol) or {}).get("level_facts") or {}
            outcome = pick_outcome(db, reading, pick, sessions, length, facts)
            outcome["open_hold"] = score.with_excess(
                outcome["open_hold"],
                baselines["population"].get("mean"),
                baselines["universe"].get("mean"),
            )
            outcomes.append((pick, outcome))
        for pick, outcome in outcomes:
            if (score.STOCK, pick.symbol, horizon) not in have:
                add(score.STOCK, pick.symbol, horizon, outcome, pick_id=pick.id)
        if (score.OVERALL, score.OVERALL, horizon) not in have:
            overall = score.overall_outcome(
                [outcome for _pick, outcome in outcomes],
                baselines,
                pool_phase=reading.pool_phase,
                levels=horizon == score.LEVELS_HORIZON,
            )
            overall["reading_id"] = reading.id
            # The horizon's last session: the month the report counts it in.
            overall["end_date"] = sessions[length - 1].isoformat()
            add(score.OVERALL, score.OVERALL, horizon, overall)
    return rows


def score_readings(
    db: Session,
    target: date,
    *,
    now: datetime | None = None,
    stats: dict[str, int] | None = None,
) -> list[AiListScore]:
    """Every due, unwritten row of the done short readings through ``target`` (not added)."""

    stamp = now or utcnow()
    readings = db.scalars(
        select(AiListReading)
        .options(
            defer(AiListReading.input_json),
            defer(AiListReading.checks_json),
            defer(AiListReading.attempts_json),
            defer(AiListReading.error),
        )
        .where(
            AiListReading.status == DONE,
            AiListReading.session_date <= target,
            AiListReading.list_kind == SHORT,
        )
        .order_by(
            AiListReading.session_date,
            AiListReading.role,
            AiListReading.prompt_version,
            AiListReading.id,
        )
    ).all()
    cache: dict[tuple, Any] = {}
    rows: list[AiListScore] = []
    finished = 0
    for reading in readings:
        due = score_reading(db, reading, target, now=stamp, cache=cache)
        if due is None:
            finished += 1
        else:
            rows.extend(due)
    if stats is not None:
        stats.update(readings_checked=len(readings), readings_finished=finished)
    return rows


def _failed(day: date | None, exc: Exception) -> dict[str, Any]:
    error = f"{type(exc).__name__}: {exc}"
    print(
        f"warning: {score.SCORE_VERSION} {day.isoformat() if day else '-'} failed: {error}",
        file=sys.stderr,
        flush=True,
    )
    return {
        "status": "failed",
        "date": day.isoformat() if day else None,
        "score_version": score.SCORE_VERSION,
        "error": error,
        "records": 0,
    }


def run_ai_short_score(
    target: date | None = None, *, dry_run: bool = False
) -> dict[str, Any]:
    """Score the short readings due by ``target`` (default: the latest stored
    session).  Never raises: a failure is a ``warning:`` line on stderr and a
    ``failed`` result, which the daily keeps on the step row only."""

    try:
        return _run(target, dry_run=dry_run)
    except Exception as exc:  # noqa: BLE001 - a warning, the daily goes on
        return _failed(target, exc)


def _run(target: date | None, *, dry_run: bool) -> dict[str, Any]:
    started = time.monotonic()
    with pipeline.SessionLocal() as db:
        day = target or db.scalar(
            select(MarketBar.trading_date)
            .order_by(MarketBar.trading_date.desc())
            .limit(1)
        )
        if day is None:
            return {"status": "no_data", "reason": "no_market_bars", "records": 0}
        stats: dict[str, int] = {"readings_checked": 0, "readings_finished": 0}
        rows = score_readings(db, day, stats=stats)
        counts: dict[str, int] = {}
        for row in rows:
            counts[row.scope] = counts.get(row.scope, 0) + 1
        result: dict[str, Any] = {
            "status": "success",
            "date": day.isoformat(),
            "score_version": score.SCORE_VERSION,
            "dry_run": dry_run,
            **stats,
            "rows": counts,
            "readings": sorted({row.reading_id for row in rows}),
            "records": 0 if dry_run else len(rows),
        }
        if dry_run:
            result["outcomes"] = [
                {
                    "reading_id": row.reading_id,
                    "session_date": row.session_date.isoformat(),
                    "prompt_version": row.prompt_version,
                    "role": row.role,
                    "scope": row.scope,
                    "subject": row.subject,
                    "horizon": row.horizon,
                    "outcome": row.outcome_json,
                }
                for row in rows
            ]
            db.rollback()
        else:
            db.add_all(rows)
            db.commit()
    result["duration_ms"] = int((time.monotonic() - started) * 1000)
    return result
