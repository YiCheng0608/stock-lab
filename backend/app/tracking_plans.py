"""Create and cancel user tracking plans (docs/spec/tracking.md 使用者追蹤計畫).

A plan copies one conditional signal's strategy, versions and levels.  It can
only be made from the latest data date of its stock: a signal of an earlier
date would start tracking on sessions that are already known.  The daily
``plan_tracking`` step (worker.plan_tracking) updates the plan afterwards.

A plan can also copy one AI list pick's checked levels (``create_plan_from_pick``,
``source_kind=ai_list``, no signal; #1148, #1142 3/4 Q3-7 A): its plan date is the
stock's latest stored bar, so the tracking starts at the next session and never
looks back at known sessions.

These functions flush but never commit; the caller owns the transaction.
The API and the daily step write a plan from different connections, so each
write is conditional on the status it was decided from (``claim_plan``): a
change committed in between is never overwritten.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .clock import utcnow
from .domain import (
    PLAN_OPEN_STATUSES,
    PLAN_TRACKING_VERSION,
    validate_signal_levels,
)
from .models import (
    AiListPick,
    AiListReading,
    DailyCandidate,
    MarketBar,
    Signal,
    StrategyVersion,
    TrackingPlan,
)
from .tracking import TRACKING_WINDOW_SESSIONS


class PlanRequestError(Exception):
    """A plan request the rules refuse; ``code`` is stable, ``status_code`` is HTTP."""

    def __init__(self, code: str, status_code: int) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code


def open_plan_for_signal(db: Session, signal_id: int) -> TrackingPlan | None:
    """The signal's plan that is not cancelled (at most one, by a unique index)."""

    return db.scalar(
        select(TrackingPlan).where(
            TrackingPlan.signal_id == signal_id,
            TrackingPlan.cancelled_at.is_(None),
        )
    )


def open_plan_ids(db: Session, signal_ids: list[int]) -> dict[int, int]:
    """``{signal_id: plan_id}`` of the signals' plans that are not cancelled."""

    if not signal_ids:
        return {}
    return dict(
        db.execute(
            select(TrackingPlan.signal_id, TrackingPlan.id).where(
                TrackingPlan.signal_id.in_(set(signal_ids)),
                TrackingPlan.cancelled_at.is_(None),
            )
        ).all()
    )


def claim_plan(db: Session, plan: TrackingPlan, **values: object) -> bool:
    """Write ``values`` only if the stored plan still has ``plan``'s status.

    The UPDATE matches the row only while its status is the one ``plan`` was
    read with and it is not cancelled, so a cancel or a daily update committed
    after that read is kept.  On SQLite the UPDATE also takes the write lock,
    which the other writer then waits for until this transaction ends.
    Returns False (and reloads ``plan``) when the stored plan changed.
    """

    table = TrackingPlan.__table__
    result = db.execute(
        update(table)
        .where(
            table.c.id == plan.id,
            table.c.status == plan.status,
            table.c.cancelled_at.is_(None),
        )
        .values(**(values or {"status": plan.status}))
    )
    db.refresh(plan)
    return result.rowcount == 1


def create_plan(
    db: Session,
    signal_id: int,
    *,
    daily_candidate_id: int | None = None,
    now: datetime | None = None,
) -> tuple[TrackingPlan, bool]:
    """Return ``(plan, created)``; an existing open plan of the signal is reused.

    Refuses (PlanRequestError) a missing signal or candidate, a candidate of
    another signal, a signal that is not conditional or whose levels are not
    legal, and a signal older than its stock's latest stored bar
    (``stale_signal``).
    """

    signal = db.get(Signal, signal_id)
    if signal is None:
        raise PlanRequestError("signal_not_found", 404)
    candidate = None
    if daily_candidate_id is not None:
        candidate = db.get(DailyCandidate, daily_candidate_id)
        if candidate is None:
            raise PlanRequestError("candidate_not_found", 404)
        if candidate.signal_id != signal.id:
            raise PlanRequestError("candidate_signal_mismatch", 422)
    existing = open_plan_for_signal(db, signal.id)
    if existing is not None:
        return existing, False
    if signal.status != "conditional":
        raise PlanRequestError("signal_not_conditional", 422)
    levels = validate_signal_levels(
        entry_type=signal.entry_type,
        reference_entry=signal.reference_entry,
        breakout_price=signal.breakout_price,
        invalid_price=signal.invalid_price,
        target_1=signal.target_1,
        target_2=signal.target_2,
    )
    pullback_zone_missing = signal.entry_type == "pullback" and (
        signal.pullback_low is None or signal.pullback_high is None
    )
    if not levels.valid or pullback_zone_missing:
        raise PlanRequestError("invalid_levels", 422)
    latest_bar_date = db.scalar(
        select(func.max(MarketBar.trading_date)).where(
            MarketBar.instrument_id == signal.instrument_id
        )
    )
    # Between a day's collect and its analyze the stock already has the new
    # bar but no signal of that date yet, so the previous signals are stale.
    if latest_bar_date is None or signal.signal_date != latest_bar_date:
        raise PlanRequestError("stale_signal", 409)
    strategy = (
        db.get(StrategyVersion, signal.strategy_version_id)
        if signal.strategy_version_id is not None
        else None
    )
    created_at = now or utcnow()
    plan = TrackingPlan(
        instrument_id=signal.instrument_id,
        signal_id=signal.id,
        daily_candidate_id=candidate.id if candidate else None,
        source_kind="candidate" if candidate else "stock",
        strategy=strategy.name if strategy else signal.entry_type,
        strategy_version_id=signal.strategy_version_id,
        formula_version=strategy.formula_version if strategy else None,
        score_version=candidate.score_version if candidate else None,
        tracking_version=PLAN_TRACKING_VERSION,
        plan_date=signal.signal_date,
        earliest_execution_date=signal.earliest_execution_date,
        entry_type=signal.entry_type,
        reference_entry=signal.reference_entry,
        pullback_low=signal.pullback_low,
        pullback_high=signal.pullback_high,
        breakout_price=signal.breakout_price,
        invalid_price=signal.invalid_price,
        target_1=signal.target_1,
        target_2=signal.target_2,
        window_sessions=TRACKING_WINDOW_SESSIONS,
        status="pending",
        status_reason="awaiting_entry",
        sessions_observed=0,
        data_quality="complete",
        created_at=created_at,
        updated_at=created_at,
    )
    nested = db.begin_nested()
    db.add(plan)
    try:
        nested.commit()
    except IntegrityError:
        # Another request created the signal's plan first.
        nested.rollback()
        existing = open_plan_for_signal(db, signal.id)
        if existing is None:
            raise
        return existing, False
    return plan, True


AI_LIST_SOURCE = "ai_list"


def open_plan_for_pick(db: Session, pick_id: int) -> TrackingPlan | None:
    """The AI list pick's plan that is not cancelled (``uq_tracking_plan_open_ai_pick``)."""

    return db.scalar(
        select(TrackingPlan).where(
            TrackingPlan.ai_list_pick_id == pick_id,
            TrackingPlan.cancelled_at.is_(None),
        )
    )


def _next_trading_day(db: Session, day: date) -> date:
    """The first day after DAY the stored calendar does not mark closed, as
    ``worker.ai_list_reading.valid_until`` counts the pick's sessions."""

    from worker.notify import is_trading_day

    cursor = day + timedelta(days=1)
    while not is_trading_day(db, cursor):
        cursor += timedelta(days=1)
    return cursor


def create_plan_from_pick(
    db: Session, pick_id: int, *, now: datetime | None = None
) -> tuple[TrackingPlan, bool]:
    """Return ``(plan, created)`` of an AI list pick; an open plan of it is reused.

    The plan copies the pick's checked levels (``display_levels_json``, on the
    list date's basis).  Its plan date is the stock's latest stored bar (the list
    date or later) and the tracking starts at the next trading day.  Refuses
    (PlanRequestError) a missing pick (``pick_not_found``), levels that did not
    pass the checks (``levels_not_checked``), a pick whose last valid day is
    before that next trading day (``list_expired``), and a stored corporate action
    after the list date up to the plan date (``corporate_action_since_list``: the
    levels are on another basis than the plan date's).
    """

    from .ai_list import corporate_action_after
    from .ai_list_score import levels_passed

    pick = db.get(AiListPick, pick_id)
    if pick is None:
        raise PlanRequestError("pick_not_found", 404)
    existing = open_plan_for_pick(db, pick.id)
    if existing is not None:
        return existing, False
    display = pick.display_levels_json
    if not levels_passed(display):
        raise PlanRequestError("levels_not_checked", 422)
    reading = db.get(AiListReading, pick.reading_id)
    latest_bar_date = db.scalar(
        select(func.max(MarketBar.trading_date)).where(
            MarketBar.instrument_id == pick.instrument_id
        )
    )
    plan_date = max(latest_bar_date or reading.list_date, reading.list_date)
    earliest = _next_trading_day(db, plan_date)
    if pick.valid_until is not None and earliest > pick.valid_until:
        raise PlanRequestError("list_expired", 409)
    if corporate_action_after(db, pick.instrument_id, reading.list_date, plan_date):
        raise PlanRequestError("corporate_action_since_list", 409)
    entry = display["entry"]
    breakout = entry["type"] == "breakout"
    low, high = float(entry["low"]), float(entry["high"])
    created_at = now or utcnow()
    plan = TrackingPlan(
        instrument_id=pick.instrument_id,
        signal_id=None,
        ai_list_pick_id=pick.id,
        daily_candidate_id=None,
        source_kind=AI_LIST_SOURCE,
        strategy=pick.setup,
        strategy_version_id=None,
        formula_version=pick.prompt_version,
        score_version=None,
        tracking_version=PLAN_TRACKING_VERSION,
        plan_date=plan_date,
        earliest_execution_date=earliest,
        entry_type=entry["type"],
        # The RR's entry, as the AI list's: a breakout's lower bound, a pullback's midpoint.
        reference_entry=low if breakout else round((low + high) / 2, 4),
        pullback_low=None if breakout else low,
        pullback_high=None if breakout else high,
        breakout_price=low if breakout else None,
        invalid_price=float(display["stop"]),
        target_1=float(display["target_1"]),
        target_2=float(display["target_2"])
        if display.get("target_2") is not None
        else None,
        window_sessions=TRACKING_WINDOW_SESSIONS,
        status="pending",
        status_reason="awaiting_entry",
        sessions_observed=0,
        data_quality="complete",
        created_at=created_at,
        updated_at=created_at,
    )
    nested = db.begin_nested()
    db.add(plan)
    try:
        nested.commit()
    except IntegrityError:
        # Another request created the pick's plan first.
        nested.rollback()
        existing = open_plan_for_pick(db, pick.id)
        if existing is None:
            raise
        return existing, False
    return plan, True


def cancel_plan(
    db: Session, plan_id: int, *, now: datetime | None = None
) -> TrackingPlan:
    """Cancel an open plan; its sessions and simulated values are kept.

    Cancelling a cancelled plan returns it unchanged; a plan that already
    ended (``plan_already_closed``) cannot be cancelled.  A daily update
    committed after the plan was read is never overwritten: the cancel is
    decided again on the stored status.  A status only moves forward, so a
    retry happens at most once per open status.
    """

    plan = db.get(TrackingPlan, plan_id)
    if plan is None:
        raise PlanRequestError("plan_not_found", 404)
    cancelled_at = now or utcnow()
    for _ in PLAN_OPEN_STATUSES:
        if plan.status == "cancelled":
            return plan
        if plan.status not in PLAN_OPEN_STATUSES:
            raise PlanRequestError("plan_already_closed", 409)
        if claim_plan(
            db,
            plan,
            status="cancelled",
            status_reason=f"cancelled_while_{plan.status}",
            cancelled_at=cancelled_at,
            updated_at=cancelled_at,
        ):
            return plan
    if plan.status == "cancelled":
        return plan
    raise PlanRequestError("plan_changed", 409)
