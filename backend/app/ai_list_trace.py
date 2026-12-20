"""Each AI pick, one by one (Issue #1671, docs/spec/ai_list_trace.md).

Read only, from the records already kept; nothing is recomputed into them and
nothing is written:

- the champion's ``done`` lists (``ai_list_readings``, ``role=champion``) and
  their picks (``ai_list_picks``): the model and prompt version of the row,
  the reasons, the entry zone, the stop and the targets as they were checked;
- the push of each list (#1603): ``rerun`` (補跑) when it was not the
  scheduler's run by 08:45 (``app.ai_list.is_rerun``, the briefing's own
  rule), else ``pushed`` (實際推送) when ``notify_sends`` has a sent message of
  that day showing it, else ``not_pushed`` (未推送);
- the result of each pick: its ``ai_list_scores`` rows (``scope=stock``), as
  they were written (達標、停損、到期、未成交…);
- until its own horizon is scored (short: T+5, hold: T+20), where it stands
  now: the checked levels walked with ``tracking_v2`` (``app.tracking``) over
  the stored bars after the list date, the same walk the score makes, marked
  with the date of the last price;
- the user's tracking plan of the pick, when there is one.

The challengers (``role=challenger``) are never shown nor sent and are not
here; the source kinds of #1602 (真實推送、歷史模擬、新模型重跑) are those of
docs/spec/backtest_data.md: a ``pushed`` or ``not_pushed`` list is the day's
08:45 list, a ``rerun`` one is not.  #1609 is the summary; this is per pick.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .ai_list import (
    BASIS_JOIN,
    BASIS_TEXT,
    CHAMPION,
    DONE,
    HOLD,
    KIND_TEXT,
    KINDS,
    LEVELS_FAILED_TEXT,
    MARK,
    SCHEDULER,
    SETUP_TEXT,
    SHORT,
    TITLES,
    _input_item,
    _taipei_minute,
    _utc,
    is_rerun,
    method_text,
    short_day,
    taipei_today,
)
from .ai_list_score import SCORE_VERSION as HOLD_SCORE_VERSION
from .ai_list_score import _round, ai_track_levels, levels_passed
from .ai_short_score import LEVELS_SESSIONS as SHORT_LEVELS_SESSIONS
from .ai_short_score import SCORE_VERSION as SHORT_SCORE_VERSION
from .ai_short_score import STOCK_HORIZONS as SHORT_HORIZONS
from .models import (
    AiListPick,
    AiListReading,
    AiListScore,
    Instrument,
    NotifySend,
    TrackingPlan,
)
from .premarket_ai import CONFIDENCE_TEXT, _news_index, _reasons
from .tracking import (
    EXECUTION_SLIPPAGE_BPS,
    ROUND_TRIP_TRANSACTION_COST_BPS,
    TRACKING_RULES_V2,
    TRACKING_WINDOW_SESSIONS,
    settle,
    track_path,
)

DEFAULT_DAYS = 10
MAX_DAYS = 30
SENT = "sent"
FAILED = "failed"

# The push of a list (UI_COPY_SPEC §10 AI 推薦逐筆).
PUSHED = "pushed"
RERUN = "rerun"
NOT_PUSHED = "not_pushed"
# Before #1603's record began (or none yet): whether it was sent is not known.
NO_RECORD = "no_record"
PUSH_TEXT = {
    PUSHED: "實際推送",
    RERUN: "補跑",
    NOT_PUSHED: "未推送",
    NO_RECORD: "無發送紀錄",
}
TRIGGER_TEXT = {SCHEDULER: "排程", "manual": "手動", "simulation": "模擬"}

# Each kind's score (its own version and horizons) and the horizon of its
# result: the short list looks 1～5 sessions and walks its levels over at most
# 5 (ai_short_score_v1, docs/spec/ai_short.md 對答案), the hold list about 20
# (ai_list_score_v1, ai_list.md 對答案).
SCORE_VERSIONS = {SHORT: SHORT_SCORE_VERSION, HOLD: HOLD_SCORE_VERSION}
HORIZONS = {SHORT: tuple(SHORT_HORIZONS), HOLD: ("t5", "t20")}
PRIMARY_HORIZON = {SHORT: "t5", HOLD: "t20"}
LEVELS_WINDOW = {SHORT: SHORT_LEVELS_SESSIONS, HOLD: TRACKING_WINDOW_SESSIONS}
HORIZON_TEXT = {"t1": "T+1", "t3": "T+3", "t5": "T+5", "t20": "T+20"}

# The result of a scored horizon (ai_list_scores.outcome_json.ai_levels).
TARGET_HIT = "target_hit"
STOPPED = "stopped"
EXPIRED = "expired"
NOT_FILLED = "not_filled"
NOT_ENTERED = "not_entered"
INCOMPARABLE = "incomparable"
LEVELS_FAILED = "levels_failed"
# A short horizon without levels (T+1, T+3): the D-open hold only.
OPEN_HOLD = "open_hold"
RESULT_TEXT = {
    TARGET_HIT: "達標",
    STOPPED: "停損",
    EXPIRED: "到期",
    NOT_FILLED: "未成交",
    NOT_ENTERED: "未進場（開盤跳過目標或停損）",
    INCOMPARABLE: "無法比較",
    LEVELS_FAILED: "價位未通過核對",
    OPEN_HOLD: "開盤買進持有",
}
# A horizon before the primary one (the hold list's T+5 of its T+20): still on
# the way, not 到期 or 未成交.
MIDWAY = "midway"
MIDWAY_WAITING = "midway_waiting"
MIDWAY_TEXT = {EXPIRED: "途中", NOT_FILLED: "尚未成交"}
MIDWAY_STATE = {EXPIRED: MIDWAY, NOT_FILLED: MIDWAY_WAITING}
# Where a pick stands now (before its horizon is scored).
WAITING = "waiting"
HOLDING = "holding"
NO_BARS = "no_bars"
FLOAT_TEXT = {
    WAITING: "未成交",
    HOLDING: "模擬浮盈虧",
    TARGET_HIT: "已達標",
    STOPPED: "已停損",
    NOT_ENTERED: "未進場（開盤跳過目標或停損）",
    INCOMPARABLE: "無法比較",
    NO_BARS: "名單日後還沒有日 K",
}
SIMULATED_NOTE = (
    f"浮盈虧與結果照 tracking_v2 以日 K 模擬：買賣各 {EXECUTION_SLIPPAGE_BPS:g} bps 滑價、"
    f"扣 {ROUND_TRIP_TRANSACTION_COST_BPS:g} bps 來回成本；不是實際成交"
)
INFERENCE = "推論"


def _pct(value: float | None) -> str | None:
    """「+2.15%」."""

    if value is None:
        return None
    return f"{value * 100:+.2f}%"


def _days(
    db: Session, kinds: tuple[str, ...], before: date | None, days: int
) -> list[date]:
    """The latest DAYS session dates with a champion done list of KINDS."""

    query = select(AiListReading.session_date).where(
        AiListReading.role == CHAMPION,
        AiListReading.status == DONE,
        AiListReading.list_kind.in_(kinds),
    )
    if before is not None:
        query = query.where(AiListReading.session_date < before)
    return list(
        db.scalars(
            query.group_by(AiListReading.session_date)
            .order_by(AiListReading.session_date.desc())
            .limit(days)
        )
    )


def push_of(
    reading: AiListReading,
    sends: list[NotifySend],
    records_since: date | None,
) -> dict[str, Any]:
    """The push of READING: 補跑, 實際推送 or 未推送 (#1603's record, SENDS: the
    messages of its kind and day that showed it)."""

    sent = sorted(
        (row for row in sends if row.outcome == SENT), key=lambda row: row.sent_at
    )
    failed = [row for row in sends if row.outcome == FAILED]
    first = sent[0] if sent else None
    sent_text = _taipei_minute(first.sent_at, reading.session_date) if first else None
    if is_rerun(reading):
        state = RERUN
        made = _taipei_minute(reading.finished_at, reading.session_date)
        trigger = TRIGGER_TEXT.get(reading.trigger, reading.trigger)
        detail = f"{trigger}執行，{made} 完成，不在 08:45 的通知裡"
        if first is not None:
            detail += f"；{sent_text} 另行送出"
    elif first is not None:
        state = PUSHED
        detail = f"{sent_text} 送出"
    elif records_since is None:
        state = NO_RECORD
        detail = "尚無發送紀錄"
    elif reading.session_date < records_since and not failed:
        # Lists before the record began may well have been sent (#1671 review).
        state = NO_RECORD
        detail = f"發送紀錄自 {short_day(records_since)} 起才有"
    else:
        state = NOT_PUSHED
        detail = "送出失敗" if failed else "沒有發送紀錄"
    return {
        "state": state,
        "text": PUSH_TEXT[state],
        "detail": detail,
        "sent_at": _utc(first.sent_at) if first else None,
        "send_ids": [row.id for row in sent],
        "failed_ids": [row.id for row in failed],
    }


def result_of(outcome: dict[str, Any]) -> tuple[str, float | None]:
    """A scored horizon's result and its return: the walk of the AI's levels
    (``ai_levels``); a short T+1／T+3 has none, only the D-open hold."""

    if "ai_levels" not in outcome:
        hold = outcome.get("open_hold") or {}
        return OPEN_HOLD, hold.get("return") if hold.get(
            "status"
        ) == "comparable" else None
    levels = outcome.get("ai_levels")
    if levels is None:
        return LEVELS_FAILED, None
    if levels.get("status") == "comparable":
        trigger = levels.get("first_trigger")
        # time_exit (short) and no trigger (hold): held to the horizon's close.
        state = (
            TARGET_HIT
            if trigger == "target_1_hit"
            else STOPPED
            if trigger == "invalidated"
            else EXPIRED
        )
        return state, levels.get("return")
    reason = levels.get("reason")
    if reason == "not_filled_by_horizon":
        return NOT_FILLED, None
    if reason in {"gap_above_target", "gap_below_invalid"}:
        return NOT_ENTERED, None
    return INCOMPARABLE, None


def _score(row: AiListScore, primary: bool = True) -> dict[str, Any]:
    outcome = row.outcome_json or {}
    state, value = result_of(outcome)
    levels = outcome.get("ai_levels") or {}
    hold = outcome.get("open_hold") or {}
    end = levels.get("settlement_date") or hold.get("exit_date")
    text = RESULT_TEXT[state]
    if not primary and state in MIDWAY_STATE:
        text = MIDWAY_TEXT[state]
        state = MIDWAY_STATE[state]
    if value is not None:
        text += f" {_pct(value)}"
    return {
        "score_id": row.id,
        "horizon": row.horizon,
        "horizon_text": HORIZON_TEXT.get(row.horizon, row.horizon),
        "score_version": row.score_version,
        "state": state,
        "return": value,
        "text": f"{HORIZON_TEXT.get(row.horizon, row.horizon)} {text}",
        "end_date": end,
        "execution_date": levels.get("execution_date"),
        "execution_price": levels.get("execution_price"),
        "first_trigger": levels.get("first_trigger"),
        "reason": levels.get("reason") if levels else outcome.get("ai_levels_reason"),
        "open_hold_return": hold.get("return"),
        "open_hold_excess": hold.get("excess"),
    }


def float_of(
    db: Session,
    pick: AiListPick,
    list_date: date,
    today: date,
    window: int = TRACKING_WINDOW_SESSIONS,
) -> dict[str, Any]:
    """Where PICK stands now: its checked levels walked with tracking_v2 over the
    stored bars after the list date, up to TODAY (at most WINDOW: the short
    list's 5, the hold list's 20), as its score walks them; the last bar's
    date is the price date."""

    from worker.pipeline import _tracking_inputs

    _bars, tracked = _tracking_inputs(
        db, pick.instrument_id, list_date, evaluation_cutoff=today
    )
    tracked = tracked[:window]
    if not tracked:
        return {
            "state": NO_BARS,
            "text": FLOAT_TEXT[NO_BARS],
            "return": None,
            "price_date": None,
            "price_source": None,
            "sessions": 0,
            "execution_date": None,
            "execution_price": None,
        }
    path = track_path(
        ai_track_levels(pick.display_levels_json), tracked, rules=TRACKING_RULES_V2
    )
    result = settle(path, len(tracked))
    last = tracked[-1]
    value = None
    if not path.executed:
        state = NOT_ENTERED if path.skip_reason else WAITING
    elif not result["comparable"]:
        state = INCOMPARABLE
    else:
        state = (
            TARGET_HIT
            if path.first_outcome == "target_1_hit"
            else STOPPED
            if path.first_outcome == "invalidated"
            else HOLDING
        )
        value = result["return_or_risk"]
    text = FLOAT_TEXT[state]
    if value is not None:
        text += f" {_pct(value)}"
    return {
        "state": state,
        "text": f"{text}（{short_day(last.trading_date)} 收盤）",
        "return": _round(value),
        "price_date": last.trading_date.isoformat(),
        "price_source": last.source,
        "sessions": len(tracked),
        "execution_date": path.execution_date.isoformat()
        if path.execution_date
        else None,
        "execution_price": path.execution_price,
    }


def _pick(
    db: Session,
    reading: AiListReading,
    pick: AiListPick,
    instrument: Instrument | None,
    news: dict[int, dict[str, Any]],
    scores: list[AiListScore],
    plan: TrackingPlan | None,
    today: date,
) -> dict[str, Any]:
    item = _input_item(reading.input_json or {}, pick.symbol)
    display = pick.display_levels_json
    entry = (pick.levels_json or {}).get("entry") or {}
    kind = reading.list_kind
    primary = PRIMARY_HORIZON[kind]
    by_horizon = {row.horizon: _score(row, row.horizon == primary) for row in scores}
    final = by_horizon.get(primary)
    current = None
    if final is None and levels_passed(display):
        current = float_of(db, pick, reading.list_date, today, LEVELS_WINDOW[kind])
    return {
        "pick_id": pick.id,
        "rank": pick.rank,
        "symbol": pick.symbol,
        "exchange": instrument.exchange if instrument else item.get("exchange"),
        "name": instrument.name if instrument else item.get("name"),
        "setup": pick.setup,
        "setup_text": SETUP_TEXT.get(pick.setup, "其他"),
        "basis_text": BASIS_JOIN.join(
            BASIS_TEXT.get(code, code) for code in pick.basis_json or []
        ),
        "confidence_text": CONFIDENCE_TEXT.get(pick.confidence, ""),
        "method_text": method_text(
            pick.setup, list(pick.basis_json or []), pick.confidence
        ),
        "reasons": _reasons(pick.reasons_json, news),
        "exit_conditions": _reasons(pick.exit_conditions_json, news),
        "levels_status": "pass" if display else "fail",
        # The checked levels as they were stored, past their validity too: a
        # record, not today's signal.
        "levels": display,
        "levels_text": None if display else LEVELS_FAILED_TEXT,
        "entry_condition": entry.get("condition") if display else None,
        "risk_reward": pick.risk_reward if display else None,
        "valid_sessions": pick.valid_sessions,
        "valid_until": pick.valid_until.isoformat() if pick.valid_until else None,
        "results": [by_horizon[key] for key in HORIZONS[kind] if key in by_horizon],
        "result": final,
        "primary_horizon": primary,
        "primary_horizon_text": HORIZON_TEXT[primary],
        "current": current,
        "plan": {"id": plan.id, "status": plan.status} if plan else None,
    }


def trace(
    db: Session,
    kind: str | None = None,
    before: date | None = None,
    days: int = DEFAULT_DAYS,
    today: date | None = None,
) -> dict[str, Any]:
    """The champion's done lists of the latest DAYS session dates before BEFORE
    (KIND, or both), newest first, each pick with its push, result and where it
    stands now."""

    if kind is not None and kind not in KINDS:
        raise ValueError(f"unknown list kind: {kind}")
    days = max(1, min(int(days), MAX_DAYS))
    today = today or taipei_today()
    kinds = (kind,) if kind else KINDS
    dates = _days(db, kinds, before, days)
    readings = (
        list(
            db.scalars(
                select(AiListReading)
                .where(
                    AiListReading.role == CHAMPION,
                    AiListReading.status == DONE,
                    AiListReading.list_kind.in_(kinds),
                    AiListReading.session_date.in_(dates),
                )
                .order_by(
                    AiListReading.session_date.desc(),
                    AiListReading.list_kind,
                    AiListReading.sequence,
                    AiListReading.id,
                )
            )
        )
        if dates
        else []
    )
    ids = [reading.id for reading in readings]
    picks = (
        list(
            db.scalars(
                select(AiListPick)
                .where(AiListPick.reading_id.in_(ids))
                .order_by(AiListPick.reading_id, AiListPick.rank)
            )
        )
        if ids
        else []
    )
    pick_ids = [pick.id for pick in picks]
    instruments = {
        row.id: row
        for row in db.scalars(
            select(Instrument).where(
                Instrument.id.in_({pick.instrument_id for pick in picks})
            )
        )
    }
    scores: dict[int, list[AiListScore]] = {}
    kind_of = {reading.id: reading.list_kind for reading in readings}
    for row in db.scalars(
        select(AiListScore)
        .where(
            AiListScore.pick_id.in_(pick_ids),
            AiListScore.scope == "stock",
            AiListScore.score_version.in_(tuple(SCORE_VERSIONS.values())),
        )
        .order_by(AiListScore.id)
    ):
        # Each kind's own score only (the hold score never scores a short list).
        if row.score_version == SCORE_VERSIONS[kind_of[row.reading_id]]:
            scores.setdefault(row.pick_id, []).append(row)
    plans = {
        row.ai_list_pick_id: row
        for row in db.scalars(
            select(TrackingPlan).where(
                TrackingPlan.ai_list_pick_id.in_(pick_ids),
                TrackingPlan.cancelled_at.is_(None),
            )
        )
    }
    sends: dict[int, list[NotifySend]] = {}
    for row in db.scalars(
        select(NotifySend).where(NotifySend.reading_id.in_(ids)).order_by(NotifySend.id)
    ):
        sends.setdefault(row.reading_id, []).append(row)
    records_since = db.scalar(select(func.min(NotifySend.session_date)))
    by_reading: dict[int, list[AiListPick]] = {}
    for pick in picks:
        by_reading.setdefault(pick.reading_id, []).append(pick)
    out = []
    for reading in readings:
        news = _news_index(reading.input_json or {})
        own = [
            row
            for row in sends.get(reading.id, [])
            # The day's message of this list (a later day's showing it is a
            # stale list, 「舊單」, not its push).
            if row.session_date == reading.session_date
            and row.kind == reading.list_kind
        ]
        rows = by_reading.get(reading.id, [])
        output = reading.output_json or {}
        out.append(
            {
                "reading_id": reading.id,
                "kind": reading.list_kind,
                "kind_text": KIND_TEXT[reading.list_kind],
                "title": TITLES[reading.list_kind],
                "session_date": reading.session_date.isoformat(),
                "list_date": reading.list_date.isoformat(),
                "sequence": reading.sequence,
                "trigger": reading.trigger,
                "prompt_version": reading.prompt_version,
                "prompt_sha256": reading.prompt_sha256,
                "model_alias": reading.model_alias,
                "llm_model": reading.llm_model,
                "finished_at": _utc(reading.finished_at),
                "finished_text": _taipei_minute(
                    reading.finished_at, reading.session_date
                ),
                "push": push_of(reading, own, records_since),
                "pick_count": len(rows),
                "empty_reason": output.get("empty_reason") if not rows else None,
                "picks": [
                    _pick(
                        db,
                        reading,
                        pick,
                        instruments.get(pick.instrument_id),
                        news,
                        scores.get(pick.id, []),
                        plans.get(pick.id),
                        today,
                    )
                    for pick in rows
                ],
            }
        )
    more = (
        bool(_days(db, kinds, dates[-1], 1)) if len(dates) == days and dates else False
    )
    return {
        "kind": kind,
        "today": today.isoformat(),
        "mark": MARK,
        "inference": INFERENCE,
        "note": SIMULATED_NOTE,
        "records_since": records_since.isoformat() if records_since else None,
        "days": [day.isoformat() for day in dates],
        "next_before": dates[-1].isoformat() if more else None,
        "readings": out,
    }
