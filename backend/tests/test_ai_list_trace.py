"""Each AI pick, one by one (Issue #1671, docs/spec/ai_list_trace.md).

``app.ai_list_trace.trace`` and ``GET /api/ai-list/trace``: the push of each
list (實際推送 from ``notify_sends``, 補跑 by the briefing's rule, 未推送
without a send record once the records began, 無發送紀錄 before), the model and prompt version of the stored row, where
a pick stands now with its price date, and the result as ``ai_list_scores``
wrote it.  The world is test_ai_list_score's: list date L (2026-12-01), session
D (2026-12-02), 20 weekday sessions of bars.
"""

from __future__ import annotations

from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import app.api as api_module
import app.main as main_module
from app import ai_list_trace
from app.main import app
from app.models import AiListScore, NotifySend, TrackingPlan
import test_ai_list_score as score_world
from test_ai_list_score import PICKS, approx, display, reading, run
from test_premarket_score import SESSIONS, instrument, path, tracked
from worker import ai_short_score as short_score

D = SESSIONS[0]
# test_ai_list_score's fixtures, by their names.
engine = score_world.engine
db = score_world.db
world = score_world.world


def _send(db, row, *, outcome="sent", day=None, kind=None, minute=45):
    day = day or row.session_date
    send = NotifySend(
        run_id="0" * 32,
        session_date=day,
        kind=kind or row.list_kind,
        trigger="scheduler",
        outcome=outcome,
        mode="photo" if outcome == "sent" else None,
        detail="",
        sent_at=datetime(day.year, day.month, day.day, 0, minute),
        message_text="",
        text_sha256="0" * 64,
        caption="",
        card_sha256=None,
        card_pages=0,
        briefing_state="new",
        stale_date=None if day == row.session_date else row.session_date,
        reading_id=row.id,
        day_reading_id=row.id if day == row.session_date else None,
        prompt_version=row.prompt_version,
        llm_model=row.llm_model,
        input_hash=row.input_hash,
        input_location=f"ai_list_readings:{row.id}.input_json",
        picks_json=[],
        gaps_json=[],
    )
    db.add(send)
    db.flush()
    return send


def _trace(db, today=SESSIONS[19], **kwargs):
    return ai_list_trace.trace(db, today=today, **kwargs)


def _only(result, reading_id):
    (found,) = [item for item in result["readings"] if item["reading_id"] == reading_id]
    return found


# --- AC-1: the push ----------------------------------------------------------------------


def test_a_list_sent_on_its_day_is_pushed(db, world):
    row = reading(db, world)
    _send(db, row)
    push = _only(_trace(db), row.id)["push"]
    assert (push["state"], push["text"], push["detail"]) == (
        "pushed",
        "實際推送",
        "08:45 送出",
    )
    assert push["sent_at"] == "2026-12-02T00:45:00+00:00"


def test_a_rerun_is_apart_from_a_push_even_when_sent_later(db, world):
    """The briefing's rule: not the scheduler's, or done after 08:45, is 補跑."""

    row = reading(db, world)
    row.trigger = "manual"
    row.finished_at = datetime(2026, 12, 2, 0, 50)
    _send(db, row, minute=55)
    push = _only(_trace(db), row.id)["push"]
    assert (push["state"], push["text"]) == ("rerun", "補跑")
    assert push["detail"] == "手動執行，08:50 完成，不在 08:45 的通知裡；08:55 另行送出"
    # The scheduler's run done after 08:45 is a rerun too.
    row.trigger = "scheduler"
    assert _only(_trace(db), row.id)["push"]["state"] == "rerun"


def test_before_any_send_record_the_push_is_unknown(db, world):
    """No notify_sends row at all (before #1603 sent its first): 無發送紀錄,
    not 未推送; the list may well have been sent (#1671 review)."""

    row = reading(db, world)
    push = _only(_trace(db), row.id)["push"]
    assert (push["state"], push["text"], push["detail"]) == (
        "no_record",
        "無發送紀錄",
        "尚無發送紀錄",
    )
    assert push["sent_at"] is None and push["send_ids"] == []


def test_without_its_send_once_records_began_it_is_not_pushed(db, world):
    row = reading(db, world)
    other = reading(db, world, with_rule_list=False)
    other.session_date = SESSIONS[1]
    db.flush()
    _send(db, other, day=SESSIONS[1])
    # A record on its own day (the other kind's message) began the records.
    _send(db, row, kind="short")
    push = _only(_trace(db), row.id)["push"]
    assert (push["state"], push["text"], push["detail"]) == (
        "not_pushed",
        "未推送",
        "沒有發送紀錄",
    )


def test_a_later_days_message_showing_it_as_old_is_not_its_push(db, world):
    """A stale list (舊單) on a later morning, or the other kind's message, does
    not make it pushed; records that start after its day say so."""

    row = reading(db, world)
    _send(db, row, day=SESSIONS[1])
    _send(db, row, kind="short")
    push = _only(_trace(db), row.id)["push"]
    assert (push["state"], push["detail"]) == ("not_pushed", "沒有發送紀錄")
    later = reading(db, world, with_rule_list=False)
    later.session_date = SESSIONS[2]
    db.flush()
    assert _only(_trace(db), row.id)["push"]["detail"] == "沒有發送紀錄"


def test_records_since_and_a_failed_send(db, world):
    row = reading(db, world)
    other = reading(db, world, with_rule_list=False)
    other.session_date = SESSIONS[3]
    other.list_date = SESSIONS[2]
    db.flush()
    _send(db, other)
    result = _trace(db)
    assert result["records_since"] == SESSIONS[3].isoformat()
    push = _only(result, row.id)["push"]
    assert (push["state"], push["text"], push["detail"]) == (
        "no_record",
        "無發送紀錄",
        "發送紀錄自 12/07 起才有",
    )
    _send(db, row, outcome="failed")
    push = _only(_trace(db), row.id)["push"]
    assert (push["state"], push["detail"]) == ("not_pushed", "送出失敗")


def test_a_failed_send_then_a_sent_one_is_pushed(db, world):
    row = reading(db, world)
    _send(db, row, outcome="failed", minute=45)
    sent = _send(db, row, minute=47)
    push = _only(_trace(db), row.id)["push"]
    assert (push["state"], push["detail"]) == ("pushed", "08:47 送出")
    assert push["send_ids"] == [sent.id] and len(push["failed_ids"]) == 1


def test_a_simulated_run_is_a_rerun(db, world):
    row = reading(db, world)
    row.trigger = "simulation"
    db.flush()
    push = _only(_trace(db), row.id)["push"]
    assert push["state"] == "rerun"
    assert push["detail"].startswith("模擬執行，")


# --- AC-1: the model and prompt version are the row's ------------------------------------


def test_model_and_prompt_version_come_from_the_row(db, world):
    row = reading(db, world, version="ai_hold_v1")
    row.llm_model = "claude-sonnet-4-5-20250929"
    row.prompt_sha256 = "a" * 64
    db.flush()
    item = _only(_trace(db), row.id)
    assert item["prompt_version"] == "ai_hold_v1"
    assert item["llm_model"] == "claude-sonnet-4-5-20250929"
    assert item["prompt_sha256"] == "a" * 64
    assert item["model_alias"] == "sonnet"
    assert (item["session_date"], item["list_date"]) == ("2026-12-02", "2026-12-01")


def test_challengers_and_lists_not_done_are_not_traced(db, world):
    champion = reading(db, world)
    challenger = reading(db, world, role="challenger", with_rule_list=False)
    failed = reading(db, world, status="failed", with_rule_list=False)
    ids = [item["reading_id"] for item in _trace(db)["readings"]]
    assert champion.id in ids
    assert challenger.id not in ids and failed.id not in ids


def test_two_champion_lists_of_a_day_each_keep_their_prompt(db, world):
    """Both kinds without ?kind=, and two done champion lists of one kind and day
    (a rerun with another prompt): each its own row and prompt version."""

    first = reading(db, world, version="ai_hold_v1")
    second = reading(db, world, version="ai_hold_v2", with_rule_list=False)
    second.sequence = first.sequence + 1
    short = reading(
        db, world, list_kind="short", version="ai_short_v1", with_rule_list=False
    )
    db.flush()
    result = _trace(db)
    assert result["kind"] is None
    versions = {
        item["reading_id"]: item["prompt_version"] for item in result["readings"]
    }
    assert versions == {
        first.id: "ai_hold_v1",
        second.id: "ai_hold_v2",
        short.id: "ai_short_v1",
    }
    assert result["days"] == [D.isoformat()]


# --- AC-1: where it stands now, with the price date ---------------------------------------


def test_before_its_horizon_a_pick_stands_where_its_levels_walk(db, world):
    """A fills at D's open 101 and closes 102: a float marked with SESSIONS[2]'s
    date; C (pullback 30-31) fills at 30.5, closes 29; F never fills (opens under
    its stop); E failed the check and is not walked."""

    row = reading(db, world)
    picks = {p["symbol"]: p for p in _only(_trace(db, SESSIONS[2]), row.id)["picks"]}
    a = picks["A"]["current"]
    assert (a["state"], a["price_date"], a["sessions"]) == ("holding", "2026-12-04", 3)
    assert a["return"] == approx(tracked(101, 102))
    assert a["text"] == f"模擬浮盈虧 {tracked(101, 102) * 100:+.2f}%（12/04 收盤）"
    assert a["execution_date"] == "2026-12-02"
    assert picks["C"]["current"]["return"] == approx(tracked(30.5, 29))
    assert picks["F"]["current"]["state"] == "waiting"
    assert picks["F"]["current"]["return"] is None
    assert picks["E"]["current"] is None
    assert picks["E"]["levels_text"] == "價位未通過核對，未顯示"
    assert all(p["result"] is None and p["results"] == [] for p in picks.values())


def test_a_target_touched_before_the_horizon_is_already_hit(db, world):
    g = instrument(db, "G")
    path(
        db, g, 50, (51, 52, 50.5, 51.5), lambda at: (55, 57, 54, 56) if at == 3 else 53
    )
    world["G"] = g
    picks = (
        (
            "G",
            False,
            "breakout",
            ["technical"],
            "high",
            display("breakout", 50, 52, 47, 56),
            None,
        ),
    )
    row = reading(db, world, picks=picks)
    (item,) = _only(_trace(db, SESSIONS[5]), row.id)["picks"]
    assert item["current"]["state"] == "target_hit"
    assert item["current"]["return"] == approx(tracked(51, 56, sell=True))
    assert item["current"]["price_date"] == SESSIONS[5].isoformat()


def test_no_bar_after_the_list_date_yet(db, world):
    row = reading(db, world)
    a = {
        p["symbol"]: p for p in _only(_trace(db, today=row.list_date), row.id)["picks"]
    }["A"]
    assert a["current"]["state"] == "no_bars" and a["current"]["price_date"] is None


# --- AC-1: the result is ai_list_scores' --------------------------------------------------


def test_the_result_is_the_scored_rows(db, world):
    row = reading(db, world)
    run(db, SESSIONS[19])
    stored = {
        (score.pick_id, score.horizon): score.outcome_json
        for score in db.scalars(
            select(AiListScore).where(
                AiListScore.reading_id == row.id, AiListScore.scope == "stock"
            )
        )
    }
    item = _only(_trace(db), row.id)
    for pick in item["picks"]:
        assert [r["horizon"] for r in pick["results"]] == ["t5", "t20"]
        for result in pick["results"]:
            outcome = stored[(pick["pick_id"], result["horizon"])]
            levels = outcome["ai_levels"]
            assert result["open_hold_return"] == outcome["open_hold"]["return"]
            if levels is None:
                assert result["state"] == "levels_failed" and result["return"] is None
            elif levels["status"] == "comparable":
                assert result["return"] == levels["return"]
                assert result["execution_date"] == levels["execution_date"]
            else:
                assert result["return"] is None
        # Scored at its horizon (hold: T+20): no float any more.
        assert pick["result"] == pick["results"][1]
        assert pick["current"] is None
    by = {p["symbol"]: p["result"] for p in item["picks"]}
    assert (by["A"]["state"], by["A"]["text"]) == (
        "expired",
        f"T+20 到期 {tracked(101, 102) * 100:+.2f}%",
    )
    assert by["F"]["state"] == "not_filled"
    assert by["E"]["state"] == "levels_failed"
    # T+5 of the hold list is on the way to T+20: not 到期 or 未成交 (#1671 review).
    t5 = {p["symbol"]: p["results"][0] for p in item["picks"]}
    assert (t5["A"]["state"], t5["A"]["text"]) == (
        "midway",
        f"T+5 途中 {t5['A']['return'] * 100:+.2f}%",
    )
    assert (t5["F"]["state"], t5["F"]["text"]) == ("midway_waiting", "T+5 尚未成交")


def test_result_states_from_the_stored_outcome():
    def outcome(**levels):
        return {"ai_levels": levels or None}

    assert ai_list_trace.result_of(
        outcome(status="comparable", first_trigger="target_1_hit", **{"return": 0.05})
    ) == ("target_hit", 0.05)
    assert ai_list_trace.result_of(
        outcome(status="comparable", first_trigger="invalidated", **{"return": -0.04})
    ) == ("stopped", -0.04)
    assert ai_list_trace.result_of(
        outcome(status="comparable", first_trigger=None, **{"return": 0.01})
    ) == ("expired", 0.01)
    assert ai_list_trace.result_of(
        outcome(status="incomparable", reason="not_filled_by_horizon")
    ) == ("not_filled", None)
    assert ai_list_trace.result_of(
        outcome(status="incomparable", reason="gap_above_target")
    ) == ("not_entered", None)
    assert ai_list_trace.result_of(outcome(status="incomparable", reason="other")) == (
        "incomparable",
        None,
    )
    assert ai_list_trace.result_of({"ai_levels": None}) == ("levels_failed", None)


def test_a_short_list_is_its_own_score_settled_at_t5(db, world):
    """ai_short_score_v1: T+1, T+3, T+5; the levels walk only at T+5 (A: no
    trigger by session 5, time_exit at its close 102); the hold score is not
    read for it, and its float walks at most 5 sessions."""

    row = reading(db, world, list_kind="short", version="ai_short_v1")
    a = {
        p["symbol"]: p
        for p in _only(_trace(db, SESSIONS[9], kind="short"), row.id)["picks"]
    }["A"]
    assert a["current"]["sessions"] == 5
    assert a["current"]["price_date"] == SESSIONS[4].isoformat()
    db.add_all(short_score.score_readings(db, SESSIONS[4]))
    db.commit()
    item = _only(_trace(db, kind="short"), row.id)
    a = {p["symbol"]: p for p in item["picks"]}["A"]
    assert [r["horizon"] for r in a["results"]] == ["t1", "t3", "t5"]
    assert a["results"][0]["state"] == "open_hold"
    assert a["results"][0]["text"].startswith("T+1 開盤買進持有 ")
    assert a["primary_horizon"] == "t5" and a["current"] is None
    assert a["result"]["state"] == "expired"
    assert a["result"]["first_trigger"] == "time_exit"
    assert a["result"]["return"] == approx(tracked(101, 102))
    assert item["kind_text"] == "短線"
    assert _trace(db, kind="hold")["readings"] == []


def test_the_users_plan_of_a_pick(db, world):
    row = reading(db, world)
    run(db, SESSIONS[4])
    item = _only(_trace(db), row.id)
    a = {p["symbol"]: p for p in item["picks"]}["A"]
    plan = TrackingPlan(
        source_kind="ai_list",
        ai_list_pick_id=a["pick_id"],
        instrument_id=world["A"].id,
        strategy="breakout",
        formula_version="ai_list_v1",
        tracking_version="plan_tracking_v2",
        plan_date=row.list_date,
        earliest_execution_date=D,
        entry_type="breakout",
        status="triggered",
    )
    db.add(plan)
    db.flush()
    a = {p["symbol"]: p for p in _only(_trace(db), row.id)["picks"]}["A"]
    assert a["plan"] == {"id": plan.id, "status": "triggered"}


# --- pages and the API --------------------------------------------------------------------


def test_days_page_newest_first(db, world):
    rows = []
    for index in range(3):
        row = reading(db, world, with_rule_list=index == 0)
        row.session_date = SESSIONS[index]
        rows.append(row)
    db.flush()
    first = _trace(db, days=2)
    assert first["days"] == [SESSIONS[2].isoformat(), SESSIONS[1].isoformat()]
    assert first["next_before"] == SESSIONS[1].isoformat()
    second = _trace(db, days=2, before=SESSIONS[1])
    assert second["days"] == [SESSIONS[0].isoformat()]
    assert second["next_before"] is None
    assert first["mark"] == "AI 推論，未經驗證" and first["inference"] == "推論"


@pytest.fixture
def client(db, monkeypatch):
    def override_get_db():
        yield db

    monkeypatch.setattr(main_module, "check_database_readiness", lambda: None)
    app.dependency_overrides[api_module.get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.pop(api_module.get_db, None)


def test_the_api(client, db, world):
    row = reading(db, world)
    db.commit()
    response = client.get("/api/ai-list/trace", params={"kind": "hold"})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "private, no-store"
    assert [item["reading_id"] for item in response.json()["readings"]] == [row.id]
    assert client.get("/api/ai-list/trace", params={"kind": "swing"}).status_code == 422
    assert client.get("/api/ai-list/trace", params={"days": 31}).status_code == 422
    assert len(PICKS) == len(response.json()["readings"][0]["picks"])
