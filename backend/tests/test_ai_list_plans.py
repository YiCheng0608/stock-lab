"""Tracking plans from the AI list (Issue #1148 AC-3; #1142 3/4 Q3-7 A).

A plan copies a pick's checked levels (``source_kind=ai_list``, no signal) and is
simulated by ``plan_tracking_v2`` from the session after its plan date, the
stock's latest stored bar; rule signals' plans are unchanged.  The fixtures are
test_plan_tracking's (breakout 100, stop 98, target one 103.2 on PLAN_DAY).
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from test_plan_tracking import (
    BUY,
    COST,
    CREATED,
    FILL,
    FLAT,
    PLAN_DAY,
    SELL,
    TARGET,
    add_bars,
    follow,
    fresh_session,
    new_plan,
    run,
    sessions_after,
    session_rows,
    stock,
)

from app import ai_list, tracking_plans
from app.api import get_db, router
from app.domain import PLAN_TRACKING_VERSION
from app.models import AiListPick, AiListReading, CorporateAction, TrackingPlan
from app.tracking_plans import (
    PlanRequestError,
    cancel_plan,
    create_plan_from_pick,
)
from worker.ai_list_reading import PROMPT_VERSION

D = sessions_after(PLAN_DAY, 1)[0]


@pytest.fixture
def db():
    with fresh_session() as session:
        yield session


def display(kind="breakout", low=100.0, high=101.0, stop=98.0, target=103.2, **extra):
    return {
        "entry": {"type": kind, "low": low, "high": high},
        "stop": stop,
        "target_1": target,
        "target_2": extra.get("target_2", 106.0),
        "risk_reward": 1.6,
        "valid_sessions": 3,
        "valid_until": extra.get("until", sessions_after(PLAN_DAY, 3)[-1]).isoformat(),
    }


def ai_pick(
    db,
    instrument,
    shown=None,
    *,
    until=None,
    session=D,
    list_date=PLAN_DAY,
    kind="hold",
):
    """One done AI list (KIND, #1234) of SESSION (list date LIST_DATE) with INSTRUMENT
    ranked 1."""

    at = datetime(session.year, session.month, session.day, 0, 22)
    reading = AiListReading(
        list_kind=kind,
        session_date=session,
        list_date=list_date,
        role="champion",
        sequence=1,
        trigger="scheduler",
        prompt_version=PROMPT_VERSION,
        prompt_sha256="0" * 64,
        schema_sha256="0" * 64,
        model_alias="sonnet",
        llm_model="claude-sonnet-5-5",
        pool_phase="morning",
        cutoff_at=at,
        input_hash="0" * 64,
        input_json={"candidates": []},
        status="done",
        output_json={},
        checks_json={},
        attempts=1,
        attempts_json=[],
        duration_ms=1000,
        usage_json={},
        started_at=at,
        finished_at=at,
    )
    db.add(reading)
    db.flush()
    until = until or sessions_after(PLAN_DAY, 3)[-1]
    shown = display(until=until) if shown is None else shown
    pick = AiListPick(
        list_kind=kind,
        reading_id=reading.id,
        session_date=session,
        prompt_version=PROMPT_VERSION,
        role="champion",
        rank=1,
        instrument_id=instrument.id,
        symbol=instrument.symbol,
        pool_sources_json=[],
        on_rule_list=False,
        setup="breakout",
        basis_json=["technical"],
        basis_primary="technical",
        confidence="medium",
        levels_json={},
        levels_check_json={},
        display_levels_json=shown or None,
        risk_reward=1.6 if shown else None,
        valid_sessions=3,
        valid_until=until,
        exit_conditions_json=[],
        reasons_json=[],
        rule_levels_json=None,
    )
    db.add(pick)
    db.flush()
    db.commit()
    return pick


def test_a_plan_copies_the_picks_checked_levels(db):
    instrument = stock(db)
    pick = ai_pick(db, instrument)
    plan, created = create_plan_from_pick(db, pick.id, now=CREATED)
    db.commit()
    assert created
    assert (plan.source_kind, plan.signal_id, plan.ai_list_pick_id) == (
        "ai_list",
        None,
        pick.id,
    )
    assert (plan.plan_date, plan.earliest_execution_date) == (PLAN_DAY, D)
    assert (plan.entry_type, plan.breakout_price, plan.reference_entry) == (
        "breakout",
        100.0,
        100.0,
    )
    assert (plan.invalid_price, plan.target_1, plan.target_2) == (98.0, 103.2, 106.0)
    assert plan.tracking_version == PLAN_TRACKING_VERSION == "plan_tracking_v2"
    assert (plan.status, plan.strategy, plan.formula_version) == (
        "pending",
        "breakout",
        PROMPT_VERSION,
    )


def test_a_pullback_keeps_its_zone_and_midpoint(db):
    instrument = stock(db)
    pick = ai_pick(db, instrument, display("pullback", 99.0, 100.0, 97.0, 103.0))
    plan, _ = create_plan_from_pick(db, pick.id, now=CREATED)
    assert (plan.pullback_low, plan.pullback_high, plan.reference_entry) == (
        99.0,
        100.0,
        99.5,
    )
    assert plan.breakout_price is None


def test_adding_the_same_pick_again_returns_its_open_plan(db):
    instrument = stock(db)
    pick = ai_pick(db, instrument)
    plan, created = create_plan_from_pick(db, pick.id, now=CREATED)
    db.commit()
    again, created_again = create_plan_from_pick(db, pick.id, now=CREATED)
    assert created and not created_again and again.id == plan.id
    cancel_plan(db, plan.id)
    db.commit()
    other, created_other = create_plan_from_pick(db, pick.id, now=CREATED)
    db.commit()
    assert created_other and other.id != plan.id
    assert ai_list.open_plans_of(db, [pick.id]) == {pick.id: other.id}


def test_the_db_allows_one_open_plan_per_pick(db):
    """``uq_tracking_plan_open_ai_pick``: a second open plan of one pick is refused by
    the DB itself; a cancelled one does not count (PR 1170 review 建議 6)."""

    instrument = stock(db)
    pick = ai_pick(db, instrument)
    plan, _ = create_plan_from_pick(db, pick.id, now=CREATED)
    db.commit()
    copy = {
        column.key: getattr(plan, column.key)
        for column in TrackingPlan.__table__.columns
        if column.key != "id"
    }
    db.add(TrackingPlan(**copy))
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()
    db.add(TrackingPlan(**{**copy, "status": "cancelled", "cancelled_at": CREATED}))
    db.flush()
    db.commit()


def test_a_concurrent_add_returns_the_plan_that_won(db, monkeypatch):
    """The IntegrityError branch: another request stored the pick's plan between the
    check and the insert; the stored plan is returned, not created again."""

    instrument = stock(db)
    pick = ai_pick(db, instrument)
    winner, _ = create_plan_from_pick(db, pick.id, now=CREATED)
    db.commit()
    real = tracking_plans.open_plan_for_pick
    calls = []

    def first_misses(session, pick_id):
        calls.append(pick_id)
        return None if len(calls) == 1 else real(session, pick_id)

    monkeypatch.setattr(tracking_plans, "open_plan_for_pick", first_misses)
    plan, created = create_plan_from_pick(db, pick.id, now=CREATED)
    assert (plan.id, created, len(calls)) == (winner.id, False, 2)
    db.commit()
    assert db.scalar(select(func.count(TrackingPlan.id))) == 1


def test_after_the_session_bar_the_plan_starts_the_next_session(db):
    """Q4 A: the plan date is the latest stored bar: D's bar stored, D+1 starts."""

    instrument = stock(db)
    pick = ai_pick(db, instrument)
    add_bars(db, instrument, [(D, FLAT)])
    plan, _ = create_plan_from_pick(db, pick.id, now=CREATED)
    assert (plan.plan_date, plan.earliest_execution_date) == (
        D,
        sessions_after(D, 1)[0],
    )


@pytest.mark.parametrize(
    ("case", "code", "status"),
    [
        ("missing", "pick_not_found", 404),
        ("failed", "levels_not_checked", 422),
        ("expired", "list_expired", 409),
        ("corporate", "corporate_action_since_list", 409),
    ],
)
def test_the_refusals(db, case, code, status):
    instrument = stock(db)
    if case == "missing":
        pick_id = 999
    elif case == "failed":
        pick_id = ai_pick(db, instrument, {}).id
    elif case == "expired":
        # Valid through D; D's bar is stored, so the next session is past it.
        pick_id = ai_pick(db, instrument, until=D).id
        add_bars(db, instrument, [(D, FLAT)])
    else:
        pick_id = ai_pick(db, instrument).id
        add_bars(db, instrument, [(D, FLAT)])
        db.add(
            CorporateAction(
                instrument_id=instrument.id,
                action_date=D,
                action_type="dividend",
                details_json={},
                source="fixture",
            )
        )
        db.flush()
    with pytest.raises(PlanRequestError) as error:
        create_plan_from_pick(db, pick_id, now=CREATED)
    assert (error.value.code, error.value.status_code) == (code, status)
    assert db.scalar(select(TrackingPlan.id)) is None


def test_valid_through_d_it_can_be_added_before_ds_bar(db):
    instrument = stock(db)
    pick = ai_pick(db, instrument, until=D)
    plan, created = create_plan_from_pick(db, pick.id, now=CREATED)
    assert created and plan.earliest_execution_date == D


def test_an_ai_list_plan_is_simulated_by_plan_tracking_v2(db):
    """AC-3: filled at the breakout with slippage, out at target one."""

    instrument = stock(db)
    pick = ai_pick(db, instrument)
    plan, _ = create_plan_from_pick(db, pick.id, now=CREATED)
    db.commit()
    days = follow(db, instrument, FILL, FLAT, TARGET)
    run(db, days[-1])
    db.refresh(plan)
    assert plan.status == "target_hit"
    assert plan.execution_date == days[0]
    assert plan.execution_price == pytest.approx(100.0 * BUY)
    assert plan.outcome_price == pytest.approx(103.2 * SELL)
    assert plan.result_return == pytest.approx(103.2 * SELL / (100.0 * BUY) - 1 - COST)
    assert [row.session_no for row in session_rows(db, plan)] == [1, 2, 3]


def test_an_opening_gap_over_target_one_is_not_entered(db):
    """plan_tracking_v2's gap rule holds for an AI list plan too."""

    instrument = stock(db)
    pick = ai_pick(db, instrument)
    plan, _ = create_plan_from_pick(db, pick.id, now=CREATED)
    db.commit()
    days = follow(db, instrument, (104.0, 105.0, 103.5, 104.5))
    run(db, days[-1])
    db.refresh(plan)
    assert (plan.status, plan.status_reason) == ("not_entered", "gap_above_target")


def test_the_rule_plans_are_unchanged_beside_an_ai_list_plan(db):
    """AC-3: a rule signal's plan tracks the same with or without an AI list plan."""

    _instrument, rule_plan = new_plan(db, "9102")
    rule_days = follow(db, _instrument, FILL, TARGET)
    run(db, rule_days[-1])
    db.refresh(rule_plan)
    alone = (
        rule_plan.status,
        rule_plan.execution_price,
        rule_plan.outcome_price,
        rule_plan.result_return,
        [(r.session_date, r.status) for r in session_rows(db, rule_plan)],
    )
    assert alone[0] == "target_hit"
    instrument = stock(db, "9103")
    pick = ai_pick(db, instrument)
    create_plan_from_pick(db, pick.id, now=CREATED)
    db.commit()
    follow(db, instrument, FILL, FLAT)
    run(db, rule_days[-1] + timedelta(days=1))
    db.refresh(rule_plan)
    assert (
        rule_plan.status,
        rule_plan.execution_price,
        rule_plan.outcome_price,
        rule_plan.result_return,
        [(r.session_date, r.status) for r in session_rows(db, rule_plan)],
    ) == alone
    assert rule_plan.signal_id is not None and rule_plan.ai_list_pick_id is None


# --- the API --------------------------------------------------------------------------


@pytest.fixture
def client(db):
    app = FastAPI()
    app.include_router(router)

    def override():
        yield db

    app.dependency_overrides[get_db] = override
    with TestClient(app) as test_client:
        yield test_client


@pytest.mark.parametrize("kind", ["short", "hold"])
def test_the_api_adds_an_ai_list_pick_and_lists_it_with_its_source(client, db, kind):
    """Either list's pick (#1234 AC-3): the plan names its list (``kind``)."""

    instrument = stock(db)
    pick = ai_pick(db, instrument, kind=kind)
    response = client.post("/api/tracking", json={"ai_list_pick_id": pick.id})
    assert response.status_code == 200
    body = response.json()
    assert body["created"] is True
    plan = body["plan"]
    assert (plan["source_kind"], plan["signal_id"], plan["ai_list_pick_id"]) == (
        "ai_list",
        None,
        pick.id,
    )
    assert plan["ai_list"] == {
        "pick_id": pick.id,
        "kind": kind,
        "rank": 1,
        "session_date": D.isoformat(),
        "list_date": PLAN_DAY.isoformat(),
        "valid_until": pick.valid_until.isoformat(),
        "mark": "AI 推論，未經驗證",
    }
    assert plan["levels"]["entry"] == 100.0 and plan["levels"]["invalid_price"] == 98.0
    again = client.post("/api/tracking", json={"ai_list_pick_id": pick.id}).json()
    assert again["created"] is False and again["plan"]["id"] == plan["id"]
    listed = client.get("/api/tracking").json()
    assert [item["id"] for item in listed["items"]] == [plan["id"]]


def test_the_api_refuses_with_the_rule_codes(client, db):
    instrument = stock(db)
    pick = ai_pick(db, instrument, {})
    response = client.post("/api/tracking", json={"ai_list_pick_id": pick.id})
    assert (response.status_code, response.json()["detail"]) == (
        422,
        "levels_not_checked",
    )
    assert client.post("/api/tracking", json={}).status_code == 422
    both = client.post("/api/tracking", json={"signal_id": 1, "ai_list_pick_id": 1})
    assert both.status_code == 422
