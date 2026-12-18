"""The AI list as the today page and 08:45 show it (#1146).

``app.ai_list.view``, ``GET /api/ai-list`` and the Telegram text and card
(``worker.notify``, ``worker.notify_card``): a done list, a day without one (the
list before it with the reason, #1142 1/4 Q1-5 A), a pick whose levels failed a
check, one past its validity, one with a corporate action after the list date,
and the cut of a text past 4096 characters (3/4). The session is MONDAY
(2026-09-07), its list date T (2026-09-04).
"""

from __future__ import annotations

import dataclasses
import re
from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.api as api_module
import app.main as main_module
from app import ai_list
from app.db import Base, enable_sqlite_foreign_keys
from app.main import app
from app.models import AiListPick, AiListReading, Instrument
from worker import notify, notify_card, pipeline
from worker.ai_list_reading import PROMPT_VERSION
from worker.premarket_reading import directive_words

MONDAY = date(2026, 9, 7)
FRIDAY = date(2026, 9, 4)
TUESDAY = date(2026, 9, 8)
THURSDAY = date(2026, 9, 3)
MODEL = "claude-sonnet-5-5"
MARKET_REASON = "根據台指期夜盤與結算價持平，推論開盤缺乏方向訊號"
PICK_REASON = "根據收盤 233 創 20 日新高、量比 1.39，推論突破格局成形"
DISPLAY = {
    "entry": {"type": "breakout", "low": 233.0, "high": 236.5},
    "stop": 226.0,
    "target_1": 243.5,
    "target_2": 254.5,
    "risk_reward": 1.5,
    "valid_sessions": 3,
    "valid_until": "2026-09-09",
}
PULLBACK = {
    "entry": {"type": "pullback", "low": 44.4, "high": 46.05},
    "stop": 42.0,
    "target_1": 48.95,
    "target_2": None,
    "risk_reward": 1.2,
    "valid_sessions": 4,
    "valid_until": "2026-09-10",
}
LEVELS_ANSWER = {
    "entry": {
        "type": "breakout",
        "low": {"price": 233.0, "refs": ["stock:1477:high_20"], "atr_multiple": 0},
        "high": {"price": 236.5, "refs": ["stock:1477:high_20"], "atr_multiple": 0.5},
        "condition": "若站上 20 日高點",
    },
    "stop": {"price": 226.0, "refs": ["stock:1477:ma10"], "atr_multiple": 0},
    "target_1": {"price": 243.5, "refs": ["stock:1477:high_60"], "atr_multiple": 0},
    "target_2": None,
    "exit_conditions": [{"text": "若外資轉為連續賣超", "refs": []}],
    "valid_sessions": 3,
}
CHECK = {
    "status": "pass",
    "prices": {
        "entry.low": {"ref": "stock:1477:high_20", "atr_multiple": 0, "price": 233.0},
        "entry.high": {
            "ref": "stock:1477:high_20",
            "atr_multiple": 0.5,
            "price": 236.5,
        },
        "stop": {"ref": "stock:1477:ma10", "atr_multiple": 0, "price": 226.0},
    },
}


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    enable_sqlite_foreign_keys(engine)
    Base.metadata.create_all(engine)
    with Session(engine, autoflush=False, expire_on_commit=False) as session:
        session.info["strategies"] = pipeline._ensure_strategies(session)
        session.commit()
        yield session
    engine.dispose()


def _instrument(db, symbol, name):
    row = db.query(Instrument).filter_by(symbol=symbol).one_or_none()
    if row is None:
        row = Instrument(
            exchange="TWSE",
            symbol=symbol,
            name=name,
            instrument_type="stock",
            status="active",
        )
        db.add(row)
        db.flush()
    return row


def _payload(corporate=False):
    facts = {
        "close": 233.0,
        "high_20": {"price": 233.0, "date": "2026-09-03"},
        "ma10": 226.1,
        "corporate_action_in_window": False,
        "corporate_action_on_session": corporate,
    }
    return {
        "candidates": [
            {
                "symbol": "1477",
                "exchange": "TWSE",
                "name": "聚陽",
                "level_facts": facts,
            },
            {"symbol": "2618", "exchange": "TWSE", "name": "長榮航", "level_facts": {}},
            {"symbol": "9999", "exchange": "TWSE", "name": "範例", "level_facts": {}},
        ],
        "market_news": [],
    }


def _output(picks=True, empty_reason=None):
    return {
        "market": {
            "stance": "neutral",
            "confidence": "low",
            "method": {"basis": ["tx_night", "taiex", "news", "us"]},
            "reasons": [
                {"text": MARKET_REASON, "refs": ["tx:night"]},
                {"text": "根據美股休市，推論隔夜消息有限", "refs": []},
            ],
        },
        "sectors": [
            {
                "group_id": "industry:28",
                "name": "PCB",
                "direction": "positive",
                "reasons": [{"text": "根據……，推論……", "refs": []}],
            }
        ],
        "picks": [] if not picks else [{"symbol": "1477"}],
        "empty_reason": empty_reason,
        "data_gaps": [{"text": "台指期日盤沒有資料", "refs": []}],
    }


def _reading(
    db,
    day=MONDAY,
    status="done",
    *,
    reason=None,
    sequence=1,
    list_date=FRIDAY,
    picks=None,
    corporate=False,
    empty_reason=None,
    version=PROMPT_VERSION,
    kind="hold",
    minute=22,
    checks=None,
    payload=None,
    trigger="scheduler",
):
    at = datetime(day.year, day.month, day.day, 0, minute)
    reading = AiListReading(
        list_kind=kind,
        session_date=day,
        list_date=list_date,
        role="champion",
        sequence=sequence,
        trigger=trigger,
        prompt_version=version,
        prompt_sha256="0" * 64,
        schema_sha256="0" * 64,
        model_alias="sonnet",
        llm_model=MODEL if status == "done" else None,
        pool_phase="morning",
        cutoff_at=at,
        input_hash="0" * 64,
        input_json=_payload(corporate) if payload is None else payload,
        status=status,
        reason=reason,
        output_json=_output(picks != [], empty_reason) if status == "done" else None,
        market_method_json=["tx_night", "taiex", "news", "us"]
        if status == "done"
        else None,
        checks_json=checks or {},
        attempts=1,
        attempts_json=[],
        duration_ms=40000,
        usage_json={},
        started_at=at,
        finished_at=at,
    )
    db.add(reading)
    db.flush()
    if status == "done":
        for pick in _picks() if picks is None else picks:
            db.add(_pick_row(db, reading, **pick))
        db.flush()
    db.commit()
    return reading


def _picks():
    return [
        {"rank": 1, "symbol": "1477", "name": "聚陽", "display": DISPLAY},
        {
            "rank": 2,
            "symbol": "2618",
            "name": "長榮航",
            "display": PULLBACK,
            "setup": "pullback_support",
            "confidence": "medium",
        },
        {"rank": 3, "symbol": "9999", "name": "範例", "display": None},
    ]


def _pick_row(
    db,
    reading,
    *,
    rank,
    symbol,
    name,
    display,
    setup="breakout",
    confidence="medium",
    reason=PICK_REASON,
):
    instrument = _instrument(db, symbol, name)
    until = date.fromisoformat(display["valid_until"]) if display else date(2026, 9, 9)
    return AiListPick(
        list_kind=reading.list_kind,
        reading_id=reading.id,
        session_date=reading.session_date,
        prompt_version=reading.prompt_version,
        role="champion",
        rank=rank,
        instrument_id=instrument.id,
        symbol=symbol,
        pool_item_id=None,
        pool_sources_json=["rule_signal"],
        on_rule_list=rank == 1,
        setup=setup,
        basis_json=["technical", "chips"],
        basis_primary="technical",
        confidence=confidence,
        levels_json=LEVELS_ANSWER,
        levels_check_json=CHECK if display else {"status": "fail"},
        display_levels_json=display,
        risk_reward=display["risk_reward"] if display else None,
        valid_sessions=display["valid_sessions"] if display else 3,
        valid_until=until,
        exit_conditions_json=LEVELS_ANSWER["exit_conditions"],
        reasons_json=[{"text": reason, "refs": ["stock:1477:price"]}],
        rule_levels_json=None,
    )


US = [
    {
        "symbol": "SPX",
        "name": "SPX",
        "status": "available",
        "trading_date": "2026-09-04",
        "freshness": "latest",
        "close": 7561.67,
        "change_pct": -0.004,
        "source": {"label": "FinMind USStockPrice ^GSPC"},
    }
]
RULES = {"status": "success", "candidate_count": 3, "items": []}


def _well_formed(text):
    """Telegram's HTML parser takes it: the only tags are <b> and </b>, paired."""

    assert text.count("<b>") == text.count("</b>")
    assert "<" not in re.sub(r"</?b>", "", text)


# --- the view -------------------------------------------------------------------------


def test_a_done_list_has_its_date_mark_method_levels_and_reasons(db):
    _reading(db)
    view = ai_list.view(db, today=MONDAY)
    assert view["status"] == "done" and view["failure"] is None
    assert (view["session_date"], view["list_date"]) == ("2026-09-07", "2026-09-04")
    assert view["is_today"] is True and view["mark"] == "AI 推論，未經驗證"
    assert view["llm_model"] == MODEL and view["prompt_version"] == PROMPT_VERSION
    assert view["market"]["basis_text"] == "台指期夜盤＞加權指數＞隔夜消息＞美股"
    assert view["market"]["stance_text"] == "中性"
    first, second, third = view["picks"]
    assert [p["rank"] for p in view["picks"]] == [1, 2, 3]
    assert (first["symbol"], first["name"], first["exchange"]) == (
        "1477",
        "聚陽",
        "TWSE",
    )
    assert first["method_text"] == "突破 · 技術面＞籌碼 · 把握中"
    assert first["levels"] == DISPLAY and first["levels_text"] is None
    assert first["risk_reward"] == 1.5 and first["expired"] is False
    assert first["entry_condition"] == "若站上 20 日高點"
    assert first["exit_conditions"][0]["text"] == "若外資轉為連續賣超"
    assert first["reasons"][0]["text"] == PICK_REASON
    assert first["level_refs"] == [
        "進場下緣 233.00＝20 日高點（09/03）",
        "進場上緣 236.50＝20 日高點（09/03） ＋0.5 倍 ATR",
        "停損 226.00＝10 日均線",
    ]
    assert first["corporate_action_on_session"] is False
    assert first["corporate_action_text"] is None
    assert second["setup_text"] == "回檔到支撐"
    assert view["data_gaps"] == ["台指期日盤沒有資料"]


def test_a_pick_whose_levels_failed_has_no_levels_and_says_so(db):
    """AC-2 (2/4 Q2-5 A): the rank, method and reasons stay; no level at all."""

    _reading(db)
    third = ai_list.view(db, today=MONDAY)["picks"][2]
    assert third["levels_status"] == "fail"
    assert third["levels"] is None and third["risk_reward"] is None
    assert third["levels_text"] == "價位未通過核對，未顯示"
    assert third["entry_condition"] is None and third["level_refs"] == []
    assert third["method_text"] == "突破 · 技術面＞籌碼 · 把握中"
    assert third["reasons"][0]["text"] == PICK_REASON


def test_a_list_of_another_day_is_not_today(db):
    _reading(db)
    view = ai_list.view(db, today=TUESDAY)
    assert view["session_date"] == "2026-09-07" and view["is_today"] is False
    assert view["failure"] is None  # the latest session is Monday's: no failed day


def test_a_pick_past_its_validity_says_so_without_levels(db):
    _reading(db)
    # Monday's first pick holds to 09/09: on 09/10 it is past.
    first, second, _ = ai_list.view(db, today=date(2026, 9, 10))["picks"]
    assert first["expired"] is True and first["levels"] is None
    assert first["expired_text"] == "價位已過有效期（3 個交易日，至 09/09）"
    assert second["expired"] is False and second["levels"] == PULLBACK


def test_a_corporate_action_after_the_list_date_keeps_the_levels_with_a_note(db):
    """Decision 7238366814 (A): the levels stay, with the warning."""

    _reading(db, corporate=True)
    first = ai_list.view(db, today=MONDAY)["picks"][0]
    assert first["corporate_action_on_session"] is True
    assert first["levels"] == DISPLAY
    assert first["corporate_action_text"] == (
        "名單日後有除權息，價位以 09/04 收盤為基準，今天的漲跌停與參考價可能不同"
    )


def test_a_corporate_action_stored_after_the_session_is_flagged_too(db):
    """#1148 Q3 A: D+1 on, an action stored since the list date (which the input
    of the morning could not know) gets the same warning; none before it."""

    from app.models import CorporateAction

    _reading(db)
    stock = _instrument(db, "1477", "聚陽")
    db.add(
        CorporateAction(
            instrument_id=stock.id,
            action_date=TUESDAY,
            action_type="dividend",
            details_json={},
            source="fixture",
        )
    )
    db.commit()
    assert ai_list.view(db, today=MONDAY)["picks"][0]["corporate_action_text"] is None
    first = ai_list.view(db, today=TUESDAY)["picks"][0]
    assert first["corporate_action_on_session"] is True
    assert first["corporate_action_text"].startswith("名單日後有除權息")
    # An action on the list date itself is in the levels' basis already.
    assert not ai_list.corporate_action_after(db, stock.id, TUESDAY, TUESDAY)


def test_the_evening_check_marks_a_pick_not_applicable_today_only(db):
    """#1148: the page reads today's ai_list_open_checks row of each pick."""

    from app.models import AiListOpenCheck

    reading = _reading(db)
    first, second, third = ai_list.view(db, today=MONDAY)["picks"]
    assert first["open_check"] is None and first["pick_id"] is not None
    for pick, applicable, reason in (
        (first, False, "gap_above_entry_high"),
        (second, True, None),
    ):
        db.add(
            AiListOpenCheck(
                reading_id=reading.id,
                pick_id=pick["pick_id"],
                check_date=MONDAY,
                list_date=FRIDAY,
                symbol=pick["symbol"],
                check_version="ai_list_open_check_v1",
                status="checked",
                applicable=applicable,
                reason=reason,
                conditions_json=[reason] if reason else [],
                open=None,
                bar_source="twse_mi_index",
                corporate_action=False,
            )
        )
    db.commit()
    first, second, third = ai_list.view(db, today=MONDAY)["picks"]
    assert first["open_check"]["text"] == "今日不適用（開盤高於不追價上限）"
    assert first["open_check"]["source"] == "twse_mi_index"
    assert second["open_check"]["applicable"] is True
    assert second["open_check"]["text"] is None
    assert third["open_check"] is None  # levels failed: nothing to check
    # Another day's check is not today's.
    assert ai_list.view(db, today=TUESDAY)["picks"][0]["open_check"] is None
    for text in ai_list.OPEN_CHECK_TEXT.values():
        assert not directive_words([text])


@pytest.mark.parametrize(
    ("status", "reason", "text"),
    [
        ("failed", "timeout", "今天的 AI 持有名單沒有產出：呼叫逾時"),
        (
            "rejected",
            "not_in_pool",
            "今天的 AI 持有名單沒有產出：名單含候選池以外的股票",
        ),
        (
            "rejected",
            "directive_words",
            "今天的 AI 持有名單沒有產出：名單含交易指示用語",
        ),
    ],
)
def test_a_failed_day_shows_the_list_before_with_its_reason(db, status, reason, text):
    """AC-2 (1/4 Q1-5 A)."""

    _reading(db, day=FRIDAY, list_date=THURSDAY)
    _reading(db, status=status, reason=reason)
    view = ai_list.view(db, today=MONDAY)
    assert view["status"] == "done"
    assert view["session_date"] == "2026-09-04" and view["is_today"] is False
    assert view["failure"] == {
        "session_date": "2026-09-07",
        "status": status,
        "reason": reason,
        "reason_text": text.split("：", 1)[1],
        "text": text,
    }
    assert [p["rank"] for p in view["picks"]] == [1, 2, 3]


def test_a_failed_then_done_day_shows_its_done_list(db):
    _reading(db, day=FRIDAY, list_date=THURSDAY)
    _reading(db, status="failed", reason="timeout")
    _reading(db, sequence=2)
    view = ai_list.view(db, today=MONDAY)
    assert view["session_date"] == "2026-09-07" and view["failure"] is None


def test_a_day_without_any_row_asked_for_shows_the_list_before(db):
    _reading(db)
    view = ai_list.view(db, session_date=TUESDAY, today=TUESDAY)
    assert view["session_date"] == "2026-09-07"
    assert view["failure"]["text"] == "今天的 AI 持有名單沒有產出：沒有產出紀錄"


def test_no_done_list_at_all_is_missing(db):
    assert ai_list.view(db, today=MONDAY)["status"] == "missing"
    _reading(db, status="failed", reason="rate_limited")
    view = ai_list.view(db, today=MONDAY)
    assert view["status"] == "missing" and view["picks"] == []
    assert view["failure"]["text"] == "今天的 AI 持有名單沒有產出：訂閱用量已達上限"


def test_an_empty_list_has_its_reason(db):
    _reading(db, picks=[], empty_reason="大盤偏空、信心不低")
    view = ai_list.view(db, today=MONDAY)
    assert view["picks"] == []
    assert view["empty_text"] == "今天 AI 沒有列股票：大盤偏空、信心不低"


def test_only_the_hold_list_is_shown(db):
    """A short list (#1231) is another list: the hold view does not read it."""

    _reading(db, version="ai_short_v1", kind="short")
    assert ai_list.view(db, today=MONDAY)["status"] == "missing"
    assert ai_list.shown_reading(db, MONDAY) is None


# --- two lists: short and hold (#1232, #1223 決定 7386772231 Q11) -----------------

SHORT_V1 = "ai_short_v1"
HORIZON = {"horizon_end": "2026-09-11", "theme_over_limit": []}


def _short(db, day=MONDAY, status="done", **kwargs):
    return _reading(
        db, day=day, status=status, version=SHORT_V1, kind="short", **kwargs
    )


def test_each_list_has_its_own_title_version_and_short_marks(db):
    """AC-1: kind=short and kind=hold read their own rows; the short list has its
    line under the title and its horizon (checks_json.horizon_end)."""

    _short(db, checks=HORIZON)
    _reading(db)
    short = ai_list.view(db, today=MONDAY, kind="short")
    hold = ai_list.view(db, today=MONDAY, kind="hold")
    assert short["status"] == hold["status"] == "done"
    assert (short["kind"], short["title"], short["prompt_version"]) == (
        "short",
        "AI 短線名單",
        SHORT_V1,
    )
    assert short["note"] == (
        "短線：預期 1～5 個交易日，波動大。AI 推論，未經驗證，不是下單指示"
    )
    assert short["mark"] == hold["mark"] == "AI 推論，未經驗證"
    assert short["horizon_end"] == "2026-09-11"
    assert short["horizon_text"] == "短線到期 09/11"
    assert (hold["kind"], hold["title"], hold["prompt_version"]) == (
        "hold",
        "AI 持有名單",
        PROMPT_VERSION,
    )
    assert hold["note"] is None and hold["horizon_text"] is None
    # The default is the hold list (the API's callers before #1232).
    assert ai_list.view(db, today=MONDAY)["kind"] == "hold"


def test_each_list_falls_back_to_its_own_list_before(db):
    """AC-1: the short list failed today (no short pool, pool_phase none) and shows
    Friday's short list with why; the hold list has its own and no failure."""

    _short(db, day=FRIDAY, list_date=THURSDAY, checks={"horizon_end": "2026-09-10"})
    row = _short(db, status="failed", reason="no_short_pool")
    row.pool_phase = "none"
    db.commit()
    _reading(db)
    short = ai_list.view(db, session_date=MONDAY, today=MONDAY, kind="short")
    assert short["status"] == "done" and short["session_date"] == "2026-09-04"
    assert short["is_today"] is False and short["pool_phase"] == "morning"
    assert short["horizon_text"] == "短線到期 09/10"
    assert short["failure"] == {
        "session_date": "2026-09-07",
        "status": "failed",
        "reason": "no_short_pool",
        "reason_text": "當天沒有短線池",
        "text": "今天的 AI 短線名單沒有產出：當天沒有短線池",
    }
    hold = ai_list.view(db, session_date=MONDAY, today=MONDAY, kind="hold")
    assert hold["session_date"] == "2026-09-07" and hold["failure"] is None
    # And the other way round: the hold list failed, the short list is today's.
    _reading(db, day=TUESDAY, list_date=MONDAY, status="rejected", reason="schema")
    _short(db, day=TUESDAY, list_date=MONDAY, checks=HORIZON)
    hold = ai_list.view(db, today=TUESDAY, kind="hold")
    assert hold["session_date"] == "2026-09-07"
    assert hold["failure"]["text"] == "今天的 AI 持有名單沒有產出：名單格式不符"
    short = ai_list.view(db, today=TUESDAY, kind="short")
    assert short["session_date"] == "2026-09-08" and short["failure"] is None


def test_each_list_is_missing_on_its_own(db):
    """AC-1: no short row at all is missing with its own sentence; the hold list
    is shown."""

    _reading(db)
    short = ai_list.view(db, today=MONDAY, kind="short")
    assert short["status"] == "missing" and short["kind"] == "short"
    assert short["title"] == "AI 短線名單" and short["failure"] is None
    assert short["missing_text"] == "尚無 AI 短線名單（每個交易日 08:21 開盤前產出）"
    assert short["picks"] == [] and short["horizon_text"] is None
    assert ai_list.view(db, today=MONDAY, kind="hold")["status"] == "done"
    # A failed short row only: missing with its failure; not_in_pool is the short pool.
    _short(db, status="rejected", reason="not_in_pool")
    short = ai_list.view(db, session_date=MONDAY, today=MONDAY, kind="short")
    assert short["status"] == "missing"
    assert short["failure"]["text"] == (
        "今天的 AI 短線名單沒有產出：名單含短線池以外的股票"
    )
    hold = ai_list.view(db, today=MONDAY, kind="hold")
    assert hold["missing_text"] is None
    # A hold list without any row is missing as well.
    db.query(AiListPick).delete()
    db.query(AiListReading).filter_by(list_kind="hold").delete()
    db.commit()
    hold = ai_list.view(db, today=MONDAY, kind="hold")
    assert hold["status"] == "missing"
    assert hold["missing_text"] == "尚無 AI 持有名單（每個交易日 08:21 開盤前產出）"


def test_a_pick_in_both_lists_is_marked_with_its_rank_in_the_other(db):
    """AC-1 (#1223 Q11 A): 「也在持有 #n」 and 「也在短線 #n」, against the other list
    as its view shows it (here the hold list falls back to Friday's), with that list's
    date when it is not this one's (review 7395347741 3: as 今日名單 #n)."""

    _short(
        db,
        checks=HORIZON,
        picks=[
            {"rank": 1, "symbol": "1477", "name": "聚陽", "display": DISPLAY},
            {"rank": 2, "symbol": "2618", "name": "長榮航", "display": PULLBACK},
        ],
    )
    _reading(
        db,
        day=FRIDAY,
        list_date=THURSDAY,
        picks=[
            {"rank": 1, "symbol": "9999", "name": "範例", "display": None},
            {"rank": 2, "symbol": "2618", "name": "長榮航", "display": PULLBACK},
        ],
    )
    _reading(db, status="failed", reason="timeout")
    short = ai_list.view(db, today=MONDAY, kind="short")
    assert [p["also_in"] for p in short["picks"]] == [
        None,
        {
            "kind": "hold",
            "rank": 2,
            "session_date": "2026-09-04",
            "text": "也在持有 #2（09/04）",
        },
    ]
    hold = ai_list.view(db, today=MONDAY, kind="hold")
    assert hold["session_date"] == "2026-09-04"
    assert [p["also_in"] for p in hold["picks"]] == [
        None,
        {
            "kind": "short",
            "rank": 2,
            "session_date": "2026-09-07",
            "text": "也在短線 #2（09/07）",
        },
    ]
    # Both of the same day: no date.
    _reading(
        db,
        sequence=2,
        picks=[{"rank": 1, "symbol": "1477", "name": "聚陽", "display": DISPLAY}],
    )
    short = ai_list.view(db, today=MONDAY, kind="short")
    assert [p["also_in"] for p in short["picks"]] == [
        {"kind": "hold", "rank": 1, "session_date": None, "text": "也在持有 #1"},
        None,
    ]
    hold = ai_list.view(db, today=MONDAY, kind="hold")
    assert hold["session_date"] == "2026-09-07"
    assert [p["also_in"]["text"] for p in hold["picks"]] == ["也在短線 #1"]
    db.query(AiListPick).filter_by(session_date=MONDAY, list_kind="hold").delete()
    db.query(AiListReading).filter_by(
        session_date=MONDAY, list_kind="hold", status="done"
    ).delete()
    db.commit()
    # Without the other list there is no mark.
    db.query(AiListPick).filter_by(list_kind="short").delete()
    db.query(AiListReading).filter_by(list_kind="short").delete()
    db.commit()
    hold = ai_list.view(db, today=MONDAY, kind="hold")
    assert all(p["also_in"] is None for p in hold["picks"])


def test_the_other_list_unreadable_leaves_only_the_badges_out(db, monkeypatch):
    """Review 7395347741 1-2: the short list raising on its read does not make the hold
    list (the page's tab, the second message) unreadable: it is done without badges,
    and the failure is logged."""

    _short(
        db,
        checks=HORIZON,
        picks=[{"rank": 1, "symbol": "1477", "name": "聚陽", "display": DISPLAY}],
    )
    _reading(
        db,
        picks=[{"rank": 1, "symbol": "1477", "name": "聚陽", "display": DISPLAY}],
    )
    shown = ai_list._shown

    def broken(db, kind, session_date, today, as_of=None):
        if kind == "short":
            raise RuntimeError("bad row")
        return shown(db, kind, session_date, today, as_of)

    monkeypatch.setattr(ai_list, "_shown", broken)
    # The logger itself, not caplog: other tests of the suite reconfigure logging.
    logged = []
    monkeypatch.setattr(
        ai_list.LOGGER, "warning", lambda message, *args: logged.append(message % args)
    )
    hold = ai_list.view(db, today=MONDAY, kind="hold")
    assert hold["status"] == "done"
    assert [p["symbol"] for p in hold["picks"]] == ["1477"]
    assert hold["picks"][0]["also_in"] is None
    assert logged == ["ai_list other list unreadable kind=short error=RuntimeError"]


def test_a_code_on_the_other_exchange_is_not_marked(db):
    """Review 7395347741 suggestion 1: the lists are matched by instrument, so the same
    code of another exchange (a stock that moved board) is not 「也在…」."""

    _short(
        db,
        checks=HORIZON,
        picks=[{"rank": 1, "symbol": "1477", "name": "聚陽", "display": DISPLAY}],
    )
    _reading(
        db,
        picks=[{"rank": 1, "symbol": "1477", "name": "聚陽", "display": DISPLAY}],
    )
    other = Instrument(
        exchange="TPEx",
        symbol="1477",
        name="聚陽",
        instrument_type="stock",
        status="delisted",
    )
    db.add(other)
    db.flush()
    db.query(AiListPick).filter_by(list_kind="short").update(
        {"instrument_id": other.id}
    )
    db.commit()
    hold = ai_list.view(db, today=MONDAY, kind="hold")
    assert hold["picks"][0]["also_in"] is None


def test_the_short_and_hold_words_have_no_order_wording():
    """The short list's line is the decided disclaimer (#1223 Q13 A): its 「不是下單
    指示」 says the list is no order; the other words have no order wording."""

    assert ai_list.SHORT_NOTE.endswith("不是下單指示")
    assert directive_words([ai_list.SHORT_NOTE.removesuffix("不是下單指示")]) == []
    texts = [
        *ai_list.TITLES.values(),
        *ai_list.SHORT_REASON_TEXT.values(),
        ai_list.missing_text("short"),
        ai_list.missing_text("hold"),
        ai_list.also_text("hold", 2),
        ai_list.horizon_text(MONDAY),
        ai_list.failure_text(MONDAY, MONDAY, "no_short_pool", "short"),
    ]
    assert directive_words(texts) == []


def test_an_unknown_kind_is_refused(db):
    with pytest.raises(ValueError):
        ai_list.view(db, today=MONDAY, kind="swing")


# --- the day ai_hold_v1 goes live: no gap (#1230 AC-2, #1223 決定 7386772231 Q1 A) ------


def test_before_the_first_hold_list_the_last_v1_list_is_shown_with_its_date(db):
    """Deploy day Monday: only ai_hold_v1 runs from 08:21; until its row is done,
    the page and the message show Friday's ai_list_v1 list, marked with its date."""

    assert PROMPT_VERSION == "ai_hold_v1"
    _reading(db, day=FRIDAY, list_date=THURSDAY, version="ai_list_v1")
    # The page before 08:21: the latest list, not today's.
    view = ai_list.view(db, today=MONDAY)
    assert view["status"] == "done" and view["prompt_version"] == "ai_list_v1"
    assert view["session_date"] == "2026-09-04" and view["is_today"] is False
    assert [p["rank"] for p in view["picks"]] == [1, 2, 3]
    # The 08:45 message asks for today: the list before, with why today has none.
    view = ai_list.view(db, session_date=MONDAY, today=MONDAY)
    assert view["status"] == "done" and view["prompt_version"] == "ai_list_v1"
    assert view["session_date"] == "2026-09-04"
    assert view["failure"]["text"] == "今天的 AI 持有名單沒有產出：沒有產出紀錄"
    # Intraday and the evening check follow the page.
    assert ai_list.shown_reading(db, MONDAY).prompt_version == "ai_list_v1"


def test_a_failed_first_hold_list_keeps_the_last_v1_list_up(db):
    _reading(db, day=FRIDAY, list_date=THURSDAY, version="ai_list_v1")
    _reading(db, status="failed", reason="timeout")
    view = ai_list.view(db, today=MONDAY)
    assert (
        view["prompt_version"] == "ai_list_v1" and view["session_date"] == "2026-09-04"
    )
    assert view["failure"]["text"] == "今天的 AI 持有名單沒有產出：呼叫逾時"


def test_the_first_done_hold_list_replaces_the_v1_list(db):
    _reading(db, day=FRIDAY, list_date=THURSDAY, version="ai_list_v1")
    _reading(db)
    view = ai_list.view(db, today=MONDAY)
    assert view["prompt_version"] == "ai_hold_v1" and view["is_today"] is True
    assert view["failure"] is None
    assert ai_list.shown_reading(db, MONDAY).prompt_version == "ai_hold_v1"


def test_a_day_with_both_versions_done_shows_the_hold_list(db):
    """v1 ran at 08:21 before a deploy later that morning, then a manual hold run."""

    _reading(db, version="ai_list_v1", minute=21)
    _reading(db, minute=40)
    view = ai_list.view(db, today=MONDAY)
    assert view["prompt_version"] == "ai_hold_v1"
    # Either way round in the table.
    _reading(db, day=TUESDAY, list_date=MONDAY, minute=21)
    _reading(db, day=TUESDAY, list_date=MONDAY, version="ai_list_v1", minute=40)
    assert ai_list.view(db, today=TUESDAY)["prompt_version"] == "ai_hold_v1"


def test_the_texts_have_no_order_wording():
    texts = [
        *ai_list.REASON_TEXT.values(),
        *ai_list.SETUP_TEXT.values(),
        ai_list.LEVELS_FAILED_TEXT,
        ai_list.EMPTY_TEXT,
        ai_list.missing_text("hold"),
        ai_list.MARK,
        ai_list.expired_text(3, MONDAY),
        ai_list.corporate_action_text(FRIDAY),
    ]
    assert directive_words(texts) == []
    # The check is not empty (PR #1153 review 2).
    assert directive_words([*texts, "今日買進"]) != []


# --- 同族群 (#1504): the picks of one list in the same group -----------------------

SEMI = {"group_id": 11, "name": "半導體業", "type": "official_industry"}
PACK = {"group_id": 31, "name": "封測", "type": "theme"}
AI_SERVER = {"group_id": 32, "name": "AI 伺服器", "type": "theme"}
TEXTILE = {"group_id": 12, "name": "紡織纖維", "type": "official_industry"}
FOUR = [
    {"rank": 1, "symbol": "1477", "name": "聚陽", "display": DISPLAY},
    {"rank": 2, "symbol": "2618", "name": "長榮航", "display": PULLBACK},
    {"rank": 3, "symbol": "9999", "name": "範例", "display": None},
    {"rank": 4, "symbol": "2330", "name": "台積電", "display": DISPLAY},
]


def _grouped(groups):
    """The input snapshot with each symbol's groups; a symbol mapped to ... has no
    groups key at all."""

    payload = _payload()
    payload["candidates"].append(
        {"symbol": "2330", "exchange": "TWSE", "name": "台積電", "level_facts": {}}
    )
    for item in payload["candidates"]:
        value = groups.get(item["symbol"], [])
        if value is not ...:
            item["groups"] = value
    return payload


def test_two_picks_of_one_industry_are_one_item_with_their_ranks(db):
    """AC-1: two picks of the same industry are one item, the failed and expired
    ones counted too (#1 is past its validity on 09-10, #3 failed its check);
    the line has the note and no date."""

    _reading(
        db,
        picks=FOUR,
        payload=_grouped({"1477": [TEXTILE], "9999": [TEXTILE], "2330": [SEMI]}),
    )
    view = ai_list.view(db, today=date(2026, 9, 10))
    assert view["picks"][0]["expired"] is True
    assert view["picks"][2]["levels_status"] == "fail"
    overlap = view["group_overlap"]
    assert overlap["items"] == [
        {
            "group_ids": [12],
            "names": ["紡織纖維"],
            "types": ["official_industry"],
            "ranks": [1, 3],
            "symbols": ["1477", "9999"],
            "count": 2,
            "text": "紡織纖維（產業）#1、#3",
        }
    ]
    assert overlap["list_date"] == "2026-09-04"
    assert overlap["source"] == ai_list.GROUP_SOURCE
    assert overlap["no_data_ranks"] == [] and overlap["no_data_symbols"] == []
    assert overlap["text"] == (
        "同族群：紡織纖維（產業）#1、#3。"
        "同族群的股票常一起漲跌，曝險重疊，不是各自獨立的機會"
    )
    assert overlap["summary"] == "同族群 1 組，曝險重疊"
    assert [p["groups"] for p in view["picks"]] == [[TEXTILE], [], [TEXTILE], [SEMI]]


def test_a_pick_of_two_groups_is_in_both_items(db):
    """AC-1: 1477 is in 紡織纖維 with #3 and in AI 伺服器 with #2: two items, the
    one with more picks first, then the best rank."""

    _reading(
        db,
        picks=FOUR,
        payload=_grouped(
            {
                "1477": [TEXTILE, AI_SERVER],
                "2618": [AI_SERVER],
                "9999": [TEXTILE],
                "2330": [SEMI, AI_SERVER],
            }
        ),
    )
    overlap = ai_list.view(db, today=MONDAY)["group_overlap"]
    assert [(i["names"], i["ranks"]) for i in overlap["items"]] == [
        (["AI 伺服器"], [1, 2, 4]),
        (["紡織纖維"], [1, 3]),
    ]
    assert overlap["text"].startswith(
        "同族群：AI 伺服器（題材）#1、#2、#4；紡織纖維（產業）#1、#3。"
    )
    assert overlap["summary"] == "同族群 2 組，曝險重疊"


def test_groups_with_the_same_picks_are_one_item_counted_once(db):
    """AC-1 (PRODUCT_SPEC §3 不得重複相加): 半導體業 and 封測 both have #1 and #4:
    one item, the industry first, two picks (not four)."""

    _reading(
        db,
        picks=FOUR,
        payload=_grouped({"1477": [SEMI, PACK], "2330": [PACK, SEMI]}),
    )
    overlap = ai_list.view(db, today=MONDAY)["group_overlap"]
    assert overlap["items"] == [
        {
            "group_ids": [11, 31],
            "names": ["半導體業", "封測"],
            "types": ["official_industry", "theme"],
            "ranks": [1, 4],
            "symbols": ["1477", "2330"],
            "count": 2,
            "text": "半導體業（產業）、封測（題材）#1、#4",
        }
    ]


def test_no_group_of_two_picks_is_no_line(db):
    """AC-1: each group has one pick at most (an ETF's empty list is no group): no
    item, no line."""

    _reading(
        db,
        picks=FOUR,
        payload=_grouped({"1477": [TEXTILE], "2618": [], "2330": [SEMI, PACK]}),
    )
    overlap = ai_list.view(db, today=MONDAY)["group_overlap"]
    assert overlap["items"] == [] and overlap["no_data_ranks"] == []
    assert overlap["text"] is None and overlap["summary"] is None
    # A list without picks has none either.
    db.query(AiListPick).delete()
    db.commit()
    assert ai_list.view(db, today=MONDAY)["group_overlap"]["items"] == []


def test_a_pick_without_a_groups_key_is_no_data_not_counted(db):
    """AC-1: 9999 and 2330 have no groups key (a snapshot before groups): 族群無資料,
    not in the industry they would share; the item of the others stays."""

    _reading(
        db,
        picks=FOUR,
        payload=_grouped(
            {"1477": [TEXTILE], "2618": [TEXTILE], "9999": ..., "2330": ...}
        ),
    )
    view = ai_list.view(db, today=MONDAY)
    overlap = view["group_overlap"]
    assert [i["ranks"] for i in overlap["items"]] == [[1, 2]]
    assert overlap["no_data_ranks"] == [3, 4]
    assert overlap["no_data_symbols"] == ["9999", "2330"]
    assert overlap["text"].endswith("不是各自獨立的機會。族群無資料：#3、#4")
    assert [p["groups"] for p in view["picks"]][2:] == [None, None]
    # Only no data: the line says so alone.
    _reading(db, day=TUESDAY, list_date=MONDAY, picks=FOUR, payload=_payload())
    overlap = ai_list.view(db, today=TUESDAY)["group_overlap"]
    assert overlap["items"] == []
    assert overlap["text"] == "族群無資料：#1、#2、#3、#4"
    assert overlap["summary"] == "族群無資料 4 檔"


def test_the_short_and_hold_lists_are_counted_apart(db):
    """AC-1: 紡織纖維 has one pick in each list: neither has a line (the same
    stock in both is 也在…, #1232)."""

    _short(
        db,
        checks=HORIZON,
        picks=[{"rank": 1, "symbol": "1477", "name": "聚陽", "display": DISPLAY}],
        payload=_grouped({"1477": [TEXTILE]}),
    )
    _reading(
        db,
        picks=[{"rank": 1, "symbol": "9999", "name": "範例", "display": None}],
        payload=_grouped({"9999": [TEXTILE]}),
    )
    for kind in ("short", "hold"):
        overlap = ai_list.view(db, today=MONDAY, kind=kind)["group_overlap"]
        assert overlap["items"] == [] and overlap["text"] is None


def test_the_list_before_is_counted_as_shown_with_its_list_date(db):
    """AC-1: today's short list failed; Friday's is shown and its overlap is that
    list's, dated its list date (Thursday). A list of none is empty."""

    _short(
        db,
        day=FRIDAY,
        list_date=THURSDAY,
        checks={"horizon_end": "2026-09-10"},
        picks=FOUR,
        payload=_grouped({"1477": [SEMI], "2330": [SEMI]}),
    )
    _short(db, status="failed", reason="timeout")
    view = ai_list.view(db, today=MONDAY, kind="short")
    assert view["failure"] is not None and view["session_date"] == "2026-09-04"
    overlap = view["group_overlap"]
    assert overlap["list_date"] == "2026-09-03"
    assert [i["ranks"] for i in overlap["items"]] == [[1, 4]]
    missing = ai_list.view(db, today=MONDAY, kind="hold")["group_overlap"]
    assert missing == {
        "list_date": None,
        "source": None,
        "items": [],
        "no_data_ranks": [],
        "no_data_symbols": [],
        "text": None,
        "summary": None,
    }


def test_the_overlap_words_have_no_order_wording(db):
    """AC-1: the line, as a list writes it, has no order wording."""

    _reading(
        db,
        picks=FOUR,
        payload=_grouped(
            {"1477": [SEMI, PACK], "2618": [AI_SERVER], "9999": ..., "2330": [SEMI]}
        ),
    )
    text = ai_list.view(db, today=MONDAY)["group_overlap"]["text"]
    assert "族群無資料" in text and "同族群：" in text
    summary = ai_list.view(db, today=MONDAY)["group_overlap"]["summary"]
    texts = [
        text,
        summary,
        ai_list.OVERLAP_NOTE,
        ai_list.GROUP_SOURCE,
        ai_list.GROUPS_NO_DATA,
    ]
    assert directive_words(texts) == []
    assert directive_words([*texts, "今日買進"]) != []


# --- 每筆風險額度 (#1508): the lots of the user's amount ------------------------------

BREAKOUT_102 = {
    "entry": {"type": "breakout", "low": 100.0, "high": 102.0},
    "stop": 96.0,
    "target_1": 110.0,
    "target_2": None,
    "risk_reward": 1.5,
    "valid_sessions": 3,
    "valid_until": "2026-09-09",
}
PULLBACK_102 = {
    **BREAKOUT_102,
    "entry": {"type": "pullback", "low": 99.0, "high": 102.0},
}
FLOAT_EDGE = {**BREAKOUT_102, "entry": {"type": "pullback", "low": 10.0, "high": 10.15}}
FLOAT_EDGE["stop"] = 9.85
SIZED = [
    {"rank": 1, "symbol": "1477", "name": "聚陽", "display": BREAKOUT_102},
    {"rank": 2, "symbol": "2618", "name": "長榮航", "display": PULLBACK_102},
    {"rank": 3, "symbol": "9999", "name": "範例", "display": None},
]
UNSET = "每筆風險額度：未設定（設定後依 AI 價位換算張數）"
SIZING_KEYS = {"per_trade_risk", "text", "basis_text"}


def test_without_an_amount_no_pick_has_lots(db):
    """AC-1: unset (and 08:45's call, with no amount) is no lots at all."""

    _reading(db, picks=SIZED)
    for view in (
        ai_list.view(db, today=MONDAY),
        ai_list.view(db, today=MONDAY, per_trade_risk=None),
    ):
        assert [pick["sizing"] for pick in view["picks"]] == [None, None, None]
        assert view["sizing"]["per_trade_risk"] is None
        assert view["sizing"]["text"] == UNSET
        assert view["sizing"]["basis_text"] == ai_list.SIZING_BASIS_TEXT


@pytest.mark.parametrize("rank,entry_type", [(1, "breakout"), (2, "pullback")])
def test_the_lots_are_of_the_entry_high(db, rank, entry_type):
    """AC-1: 20,000 ÷ ((102.00 − 96.00) × 1,000) is 3 lots of 6,000 for a breakout
    and a pullback alike (the zone's high, not reference_entry: 5 lots)."""

    _reading(db, picks=SIZED)
    view = ai_list.view(db, today=MONDAY, per_trade_risk=20000)
    pick = view["picks"][rank - 1]
    assert pick["levels"]["entry"]["type"] == entry_type
    assert pick["sizing"] == {
        "status": "lots",
        "entry_price": 102.0,
        "stop": 96.0,
        "risk_per_lot": 6000,
        "lots": 3,
        "text": "依每筆風險額度換算 3 張（每張風險 6,000 元）",
    }
    assert view["sizing"] == {
        "per_trade_risk": 20000,
        "text": "每筆風險額度 20,000 元，依 AI 價位換算張數",
        "basis_text": ai_list.SIZING_BASIS_TEXT,
    }


def test_the_lots_are_not_floored_from_a_float(db):
    """AC-1: 900 ÷ ((10.15 − 9.85) × 1,000) is 3, not 2 of 2.9999…."""

    assert 900 / ((10.15 - 9.85) * 1000) < 3
    _reading(db, picks=[{**SIZED[0], "display": FLOAT_EDGE}])
    sizing = ai_list.view(db, today=MONDAY, per_trade_risk=900)["picks"][0]["sizing"]
    assert sizing["risk_per_lot"] == 300 and sizing["lots"] == 3


def test_many_lots_have_thousands_separators():
    """PR #1510 review: the lots read like the amounts, 「10,000,000 張」."""

    tiny = {**BREAKOUT_102, "entry": {"type": "breakout", "low": 9.99, "high": 10.0}}
    tiny["stop"] = 9.99
    sizing = ai_list.pick_sizing(tiny, 100_000_000)
    assert sizing["risk_per_lot"] == 10 and sizing["lots"] == 10_000_000
    assert sizing["text"] == "依每筆風險額度換算 10,000,000 張（每張風險 10 元）"


def test_an_amount_below_one_lot_says_so_not_zero_lots(db):
    """AC-1: 5,999 of a 6,000 lot is below one lot, 0 lots, never 「0 張」."""

    _reading(db, picks=SIZED)
    sizing = ai_list.view(db, today=MONDAY, per_trade_risk=5999)["picks"][0]["sizing"]
    assert sizing["status"] == "below_one_lot" and sizing["lots"] == 0
    assert sizing["text"] == "每筆風險額度不足 1 張（每張風險 6,000 元）"
    assert "0 張" not in sizing["text"]
    exact = ai_list.view(db, today=MONDAY, per_trade_risk=6000)["picks"][0]["sizing"]
    assert exact["status"] == "lots" and exact["lots"] == 1


def test_a_pick_without_levels_shown_has_no_lots(db):
    """AC-1: levels failed, or past their validity: no lots."""

    _reading(db, picks=SIZED)
    failed = ai_list.view(db, today=MONDAY, per_trade_risk=20000)["picks"][2]
    assert failed["levels_status"] == "fail" and failed["sizing"] is None
    # The picks hold to 09/09: on 09/10 they are past.
    for pick in ai_list.view(db, today=date(2026, 9, 10), per_trade_risk=20000)[
        "picks"
    ]:
        assert pick["levels"] is None and pick["sizing"] is None


@pytest.mark.parametrize("stop", [102.0, 103.0])
def test_a_lot_that_risks_nothing_has_no_lots_and_is_logged(db, monkeypatch, stop):
    """AC-1: the checks rule a stop at or over the entry high out; a hand-made one
    is no lots, logged (recorded on the logger itself: other suites reconfigure
    logging, so caplog is not reliable in the full run)."""

    logged: list[str] = []
    monkeypatch.setattr(
        ai_list.LOGGER, "warning", lambda message, *args: logged.append(message % args)
    )
    bad = {**BREAKOUT_102, "stop": stop}
    _reading(db, picks=[{**SIZED[0], "display": bad}])
    pick = ai_list.view(db, today=MONDAY, per_trade_risk=20000)["picks"][0]
    assert pick["levels"] is not None and pick["sizing"] is None
    assert logged == ["ai_list sizing risk per lot <= 0 symbol=1477"]


def test_a_not_applicable_or_ex_rights_pick_still_has_its_lots(db):
    """The lots are of the levels shown: a corporate-action pick keeps them."""

    _reading(db, picks=SIZED, corporate=True)
    pick = ai_list.view(db, today=MONDAY, per_trade_risk=20000)["picks"][0]
    assert pick["corporate_action_text"] and pick["sizing"]["lots"] == 3


def test_both_lists_have_the_lots_and_the_empty_list_the_same_keys(db):
    """AC-1: the short and hold lists both; ``_empty`` has the same ``sizing`` keys."""

    for kind in ai_list.KINDS:
        empty = ai_list.view(db, today=MONDAY, kind=kind, per_trade_risk=20000)
        assert empty["status"] == "missing"
        assert set(empty["sizing"]) == SIZING_KEYS
        assert empty["sizing"]["per_trade_risk"] == 20000
        assert ai_list.view(db, today=MONDAY, kind=kind)["sizing"]["text"] == UNSET
    _reading(db, picks=SIZED)
    _short(db, picks=SIZED)
    for kind in ai_list.KINDS:
        view = ai_list.view(db, today=MONDAY, kind=kind, per_trade_risk=20000)
        assert view["kind"] == kind and set(view["sizing"]) == SIZING_KEYS
        assert [p["sizing"] and p["sizing"]["lots"] for p in view["picks"]] == [
            3,
            3,
            None,
        ]
    done = ai_list.view(db, today=MONDAY)
    assert "sizing" in done
    assert set(ai_list._empty("hold", "v", MONDAY, None)) <= set(done)


def test_the_sizing_words_have_no_order_wording(db):
    """AC-1: no order wording, and none of 建議／下單／掛單／買進／賣出."""

    _reading(db, picks=SIZED)
    texts = [
        ai_list.SIZING_UNSET_TEXT,
        ai_list.SIZING_BASIS_TEXT,
        ai_list.view(db, today=MONDAY, per_trade_risk=20000)["sizing"]["text"],
        ai_list.view(db, today=MONDAY, per_trade_risk=20000)["picks"][0]["sizing"][
            "text"
        ],
        ai_list.view(db, today=MONDAY, per_trade_risk=1)["picks"][0]["sizing"]["text"],
    ]
    assert directive_words(texts) == []
    for text in texts:
        for word in ("建議", "下單", "掛單", "買進", "賣出"):
            assert word not in text, (word, text)
    assert directive_words([*texts, "今日買進"]) != []


# --- the API -------------------------------------------------------------------------


@pytest.fixture
def client(db, monkeypatch):
    def override_get_db():
        yield db

    monkeypatch.setattr(main_module, "check_database_readiness", lambda: None)
    app.dependency_overrides[api_module.get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.pop(api_module.get_db, None)


def test_the_api_gives_the_latest_or_a_dates_list(client, db):
    assert client.get("/api/ai-list").json()["status"] == "missing"
    _reading(db, day=FRIDAY, list_date=THURSDAY)
    _reading(db, status="failed", reason="timeout")
    latest = client.get("/api/ai-list").json()
    assert latest["session_date"] == "2026-09-04"
    assert latest["failure"]["session_date"] == "2026-09-07"
    friday = client.get("/api/ai-list", params={"date": "2026-09-04"}).json()
    assert friday["session_date"] == "2026-09-04" and friday["failure"] is None
    assert friday["picks"][2]["levels_text"] == "價位未通過核對，未顯示"


def test_the_api_gives_each_kind(client, db):
    """AC-1 (#1232): ``kind=short|hold``; the default is hold; another is 422."""

    _short(db, checks=HORIZON)
    _reading(db, day=FRIDAY, list_date=THURSDAY)
    short = client.get("/api/ai-list", params={"kind": "short"}).json()
    assert short["kind"] == "short" and short["session_date"] == "2026-09-07"
    assert short["horizon_text"] == "短線到期 09/11"
    hold = client.get("/api/ai-list", params={"kind": "hold"}).json()
    assert hold["kind"] == "hold" and hold["session_date"] == "2026-09-04"
    assert client.get("/api/ai-list").json()["kind"] == "hold"
    assert client.get("/api/ai-list", params={"kind": "swing"}).status_code == 422


# --- the Telegram text and card --------------------------------------------------------


def _card(db, today=MONDAY, rules=RULES):
    return notify.content(
        today, ai_list.view(db, session_date=today, today=today), US, rules
    )


def test_the_text_is_the_ai_list_with_its_date_and_mark(db):
    """AC-1."""

    _reading(db, corporate=True)
    message = notify.text(_card(db))
    _well_formed(message)
    lines = message.splitlines()
    assert lines[:11] == [
        "📋 <b>AI 持有名單 2026/09/07（一）開盤前</b> · AI 推論，未經驗證",
        "AI 持有名單 今日新單・生成 08:22・基準日 09/04",
        f"模型 {MODEL}・提示 {PROMPT_VERSION}",
        f"<b>大盤</b> 中性（把握低）：{MARKET_REASON}",
        "<b>族群</b>：PCB 可能正向",
        "<b>1. 1477 聚陽</b>｜突破｜把握中",
        "　進場 站上 233.00（不追 236.50）｜停損 226.00｜目標 243.50／254.50｜RR 1.50"
        "（除權息，價位以 09/04 為基準）",
        f"　{PICK_REASON}",
        "<b>2. 2618 長榮航</b>｜回檔到支撐｜把握中",
        "　進場區 44.40～46.05｜停損 42.00｜目標 48.95｜RR 1.20",
        f"　{PICK_REASON}",
    ]
    assert lines[11:14] == [
        "<b>3. 9999 範例</b>｜突破｜把握中",
        "　價位未通過核對，未顯示",
        f"　{PICK_REASON}",
    ]
    assert "（規則名單 3 檔見今日名單頁）" in lines
    assert "🌎 <b>隔夜美股</b>（09/04 收盤）" in lines
    card_text = re.sub(r"<[^>]+>", "\n", notify_card.card_html(_card(db)))
    assert directive_words([message, card_text]) == []
    assert directive_words([message, "今日買進"]) != []


def test_a_failed_day_sends_the_list_before_with_its_first_line(db):
    """AC-2 (1/4 Q1-5 A): the first line says why, the title the list's date."""

    _reading(db, day=FRIDAY, list_date=THURSDAY)
    _reading(db, status="failed", reason="timeout")
    card = _card(db)
    lines = notify.text(card).splitlines()
    # #1603: today's failure first, the list before marked as not today's signal.
    first = "AI 持有名單 今日失敗：呼叫逾時；以下是舊單，非今日訊號（09/04）"
    assert lines[:2] == [
        first,
        "📋 <b>AI 持有名單 2026/09/04（五）開盤前</b> · AI 推論，未經驗證",
    ]
    assert notify.caption(card) == (
        "<b>AI 持有名單 09/07（一）</b>・今日失敗・舊單，非今日訊號（09/04）"
        "・3 檔・AI 推論，未經驗證"
    )
    html = notify_card.card_html(card)
    assert '<span class="stale">舊單</span>' in html
    assert first in html


def test_no_list_at_all_sends_one_line_and_the_us_block(db):
    _reading(db, status="failed", reason="timeout")
    card = _card(db, rules={"status": "not_computed"})
    lines = notify.text(card).splitlines()
    assert lines[0] == "AI 持有名單 今日失敗：呼叫逾時"
    assert (
        "（規則名單：無資料）" in lines and "🌎 <b>隔夜美股</b>（09/04 收盤）" in lines
    )
    assert notify_card.card_height(card) > 0 and "隔夜美股" in notify_card.card_html(
        card
    )


def test_a_reading_that_cannot_be_read_still_sends_the_us_block(db, monkeypatch):
    def broken(*args, **kwargs):
        raise KeyError("output_json of another shape")

    monkeypatch.setattr(ai_list, "view", broken)
    card, _hold = notify.read(db, MONDAY)
    assert card.ai.status == notify.AI_ERROR and card.ai.error == "KeyError"
    message = notify.text(card)
    assert notify.AI_UNREADABLE["short"] in message.splitlines()
    assert "隔夜美股" in message
    assert notify.AI_UNREADABLE["short"] in notify_card.card_html(card)


def test_a_long_text_cuts_the_reasons_from_the_last_pick_then_the_picks(db):
    """AC-3 (3/4): reasons from the last pick up first, then the picks from the last."""

    long = "根據" + "長" * 600 + "，推論可能續強"
    picks = [
        {"rank": n, "symbol": f"{1000 + n}", "name": f"名{n}", "display": DISPLAY}
        for n in range(1, 11)
    ]
    reading = _reading(db, picks=[])
    for pick in picks:
        db.add(_pick_row(db, reading, reason=long, **pick))
    db.commit()
    card = _card(db)
    full = notify.ai_list_lines(card.ai, 10, 10)
    assert notify.length("\n".join(full)) > notify.MAX_CHARS
    message = notify.text(card)
    _well_formed(message)
    assert notify.length(message) <= notify.MAX_CHARS
    # Every pick is still there with its levels; only the first ones keep a reason.
    assert all(
        f"<b>{n}. {1000 + n} 名{n}</b>｜突破｜把握中" in message for n in range(1, 11)
    )
    kept = message.count(long)
    assert 0 < kept < 10
    lines = message.splitlines()
    heads = [
        i for i, line in enumerate(lines) if line.startswith("<b>") and ". " in line
    ]
    with_reason = [i for i in heads if lines[i + 2] == f"　{long}"]
    assert with_reason == heads[:kept]
    assert "（規則名單 3 檔見今日名單頁）" in lines


def test_a_text_still_too_long_without_reasons_cuts_the_last_picks(db, monkeypatch):
    _reading(db)
    card = _card(db)
    no_reasons = "\n".join(
        [
            *notify.ai_list_lines(card.ai, 3, 0),
            card.rule_line,
            "",
            *notify.us_lines(card.us),
        ]
    )
    # Room for the text without reasons less one line: the last pick goes.
    monkeypatch.setattr(notify, "MAX_CHARS", notify.length(no_reasons) - 5)
    message = notify.text(card)
    assert PICK_REASON not in message
    assert "<b>3. 9999 範例</b>" not in message and "<b>2. 2618 長榮航</b>" in message
    assert "另 1 檔見今日名單頁" in message.splitlines()


def test_the_card_has_the_picks_levels_and_the_rule_line(db):
    _reading(db, corporate=True)
    card = _card(db)
    html = notify_card.card_html(card)
    assert '<span class="badge">AI 推論，未經驗證</span>' in html
    assert '<span class="name line">1. 1477 聚陽</span>' in html
    assert "進場 站上 233.00（不追 236.50）</div>" in html
    assert "停損 226.00｜目標 243.50／254.50｜RR 1.50</div>" in html
    assert '<div class="corp line">（除權息，價位以 09/04 為基準）</div>' in html
    assert '<div class="levels line hidden muted">價位未通過核對，未顯示</div>' in html
    assert "（規則名單 3 檔見今日名單頁）" in html
    assert 'class="stale"' not in html  # today's list
    assert notify.caption(card) == (
        "<b>AI 持有名單 09/07（一）</b>・今日新單・3 檔・AI 推論，未經驗證"
    )
    # Three picks, one with the note: the height adds each fixed part.
    base = notify_card.card_height(
        notify.Content(MONDAY, notify.AiList("missing", line="x"), card.us, 3)
    )
    assert notify_card.card_height(card) > base


def test_an_empty_list_sends_its_reason(db):
    """PR #1153 review, suggestion 2: the text, the card and its height."""

    _reading(db, picks=[], empty_reason="大盤偏空、信心不低")
    card = _card(db)
    assert "今天 AI 沒有列股票：大盤偏空、信心不低" in notify.text(card).splitlines()
    html = notify_card.card_html(card)
    assert '<div class="reason">今天 AI 沒有列股票：大盤偏空、信心不低</div>' in html
    assert (
        notify.caption(card)
        == "<b>AI 持有名單 09/07（一）</b>・今日無推薦・0 檔・AI 推論，未經驗證"
    )
    p = notify_card
    without = notify.Content(
        MONDAY, dataclasses.replace(card.ai, empty=None), card.us, 3
    )
    assert p.card_height(card) == p.card_height(without) + p.AI_REASON_H


def test_a_rule_list_that_cannot_be_read_is_no_data(db, monkeypatch):
    """PR #1153 review, suggestion 1: the message still goes, with one line."""

    import app.candidate_view

    def broken(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(app.candidate_view, "candidate_list", broken)
    _reading(db)
    _short, card = notify.read(db, MONDAY)
    assert card.rule_count is None
    assert notify.RULE_LIST_MISSING in notify.text(card).splitlines()
    assert card.ai.done and len(card.ai.picks) == 3


def test_the_cards_levels_are_two_lines_and_sectors_one_each(db):
    """PR #1153 review 1: one levels line is cut at the card's 448 px."""

    _reading(db)
    card = _card(db)
    first = card.ai.picks[0]
    assert first.level_lines == (
        "進場 站上 233.00（不追 236.50）",
        "停損 226.00｜目標 243.50／254.50｜RR 1.50",
    )
    assert card.ai.picks[2].level_lines == ("價位未通過核對，未顯示",)
    html = notify_card.card_html(card)
    assert (
        '<div class="levels line">停損 226.00｜目標 243.50／254.50｜RR 1.50</div>'
        in html
    )
    assert '<div class="sector line">PCB 可能正向</div>' in html
