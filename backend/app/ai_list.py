"""The AI list as the today page and 08:45 show it (Issue #1146, docs/spec/ai_list.md).

``worker.ai_list`` stores each run of a trading day as an ``ai_list_readings`` row
(``sequence`` 1, 2, ...) and the picks of a ``done`` one as ``ai_list_picks`` rows;
none is ever changed.  ``view`` is the one reading of the list both the page
(``GET /api/ai-list``) and the Telegram message (``worker.notify``) read:

- the day: SESSION_DATE when given, else the latest session with a row;
- its ``done`` row when it has one;
- else (the day failed, was rejected, or has no row) the latest ``done`` row before
  it, with ``failure`` saying why the day has none (#1142 1/4 Q1-5 A: the list
  before stays up, marked with its own date);
- ``status=missing`` when there is no ``done`` row at all.

A pick whose levels failed a check has no levels (``display_levels_json`` is null):
its rank, method and reasons stay, and its levels read 「價位未通過核對，未顯示」
(2/4 Q2-5 A).  A pick past ``valid_until`` reads 「價位已過有效期」 and has no
levels shown either.  A pick with a corporate action after the list date
(``level_facts.corporate_action_on_session``, or one stored or announced since, up to
today: #1148, #1942) keeps its levels, with a note that they are on the list date's
basis.  Each pick also has today's 今日不適用 check (``ai_list_open_checks``, the
evening's official bar; #1148) and its open tracking plan.

The words below are the one wording of the page and the message
(docs/UI_COPY_SPEC.md §10 AI 名單).  There are two lists (#1232, #1223 決定
7386772231 Q11, Q12): ``kind=short`` (``ai_short_v1``, #1231) and
``kind=hold``; each is read, and falls back to its own list before, on its
own.  Only the champion is shown, of any prompt version of its kind: for the
hold list ``ai_list_v1`` before the day ``ai_hold_v1`` went live and
``ai_hold_v1`` since.  The day the version changes has no gap: until the new
version's row is done, the latest done ``ai_list_v1`` one is shown with its
date (#1223 決定 7386772231 Q1 A).  A day with done rows of both versions shows
the running version's.  A pick that is in the other list as that list is shown
too has ``also_in`` (「也在持有 #2」, with the other list's date when it is not this
list's: 「也在持有 #2（11/26）」); the other list that cannot be read only leaves the
badges out (logged), this list is shown all the same. A short list has its horizon
(``checks_json.horizon_end``, 「短線到期 12/10」).  Each list has its 同族群 line
(``group_overlap``, #1504): its picks in the same official industry or theme of
its input snapshot, counted within the list, not across the two.  With the
user's 每筆風險額度 (``per_trade_risk``, #1508; the page passes it, 08:45 does
not), each list has its ``sizing`` line and each pick with levels its lots:
the amount ÷ ((entry high − stop) × 1,000 shares), rounded down.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta, timezone
from decimal import ROUND_CEILING, Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any

from sqlalchemy import case, desc, func, select
from sqlalchemy.orm import Session

from .clock import utcnow
from .models import (
    AiListOpenCheck,
    AiListPick,
    AiListReading,
    CorporateAction,
    Instrument,
    TrackingPlan,
)
from .premarket_ai import (
    CONFIDENCE_TEXT,
    DIRECTION_TEXT,
    STANCE_TEXT,
    _news_index,
    _reasons,
    input_gaps,
)
from .premarket_ai import REASON_TEXT as PREMARKET_REASON_TEXT

if TYPE_CHECKING:
    from .announced_actions import AnnouncedActions

LOGGER = logging.getLogger(__name__)

CHAMPION = "champion"
HOLD = "hold"
SHORT = "short"
KINDS = (SHORT, HOLD)
DONE = "done"
MISSING = "missing"
TAIPEI = timezone(timedelta(hours=8))
# The morning's state of each list (#1603): today's own list (new, empty), one
# that was not the scheduler's run by 08:45 (rerun), today's failure (failed:
# failed or rejected; missing: no row).  A list of another day is stale.
SCHEDULER = "scheduler"
# worker.notify.SEND_TIME, the 08:45 message (app does not import worker; test_briefing
# locks the two together).
SEND_CUTOFF = (8, 45)
NEW = "new"
EMPTY = "empty"
RERUN = "rerun"
FAILED = "failed"
BRIEFING_TEXT = {
    NEW: "今日新單",
    EMPTY: "今日無推薦",
    RERUN: "補跑",
    FAILED: "今日失敗",
    MISSING: "今日未產出",
}
STALE_TEXT = "舊單，非今日訊號"
WEEKDAYS = "一二三四五六日"

# Each list's title and its short name (#1223 Q11 A).
TITLES = {SHORT: "AI 短線名單", HOLD: "AI 持有名單"}
KIND_TEXT = {SHORT: "短線", HOLD: "持有"}
MARK = "AI 推論，未經驗證"
# The short list's line under its title (#1223 Q13 A).
SHORT_NOTE = "短線：預期 1～5 個交易日，波動大。AI 推論，未經驗證，不是下單指示"
LEVELS_FAILED_TEXT = "價位未通過核對，未顯示"
EMPTY_TEXT = "今天 AI 沒有列股票："
SETUP_TEXT = {
    "breakout": "突破",
    "pullback_support": "回檔到支撐",
    "oversold_rebound": "跌深反彈",
    "theme_momentum": "題材發酵",
    "news_catalyst": "消息催化",
    "chip_accumulation": "籌碼集中",
    # ai_hold_v1 (#1230).
    "trend_follow": "趨勢延續",
    "fundamental_growth": "營收獲利成長",
}
BASIS_TEXT = {
    "news": "消息",
    "chips": "籌碼",
    "technical": "技術面",
    "sector": "族群",
    "market": "大盤",
    "fundamental": "基本面",
}
MARKET_BASIS_TEXT = {
    "us": "美股",
    "tx_night": "台指期夜盤",
    "tx_day": "台指期日盤",
    "news": "隔夜消息",
    "taiex": "加權指數",
}
BASIS_JOIN = "＞"
ENTRY_TYPE_TEXT = {"breakout": "突破", "pullback": "拉回"}
# reason -> the short sentence after 「…的 AI 名單沒有產出：」: the call's failures as
# premarket_v1 has them, the list checks of ai_list_v1 (docs/spec/ai_list.md 核對),
# and a day without any row.
REASON_TEXT = {
    **{
        key: value
        for key, value in PREMARKET_REASON_TEXT.items()
        if key
        not in ("additions_present", "coverage", "reprice_without_levels", "schema")
    },
    "schema": "名單格式不符",
    "not_in_pool": "名單含候選池以外的股票",
    # ai_short_v1 (#1231): the day has no short pool, nothing was called.
    "no_short_pool": "當天沒有短線池",
    "duplicate_pick": "名單有重複的股票",
    "rank_not_contiguous": "名次不連號",
    "empty_without_reason": "空名單沒有寫原因",
    "unknown_news_ref": "名單引用了不在輸入裡的新聞",
    "directive_words": "名單含交易指示用語",
    MISSING: "沒有產出紀錄",
}
OTHER_REASON = "其他原因"
# A short list's pool is the short pool (docs/spec/ai_short.md 輸出與核對).
SHORT_REASON_TEXT = {"not_in_pool": "名單含短線池以外的股票"}
# The level fields a price may stand on (ai_list_reading.PRICE_FIELDS and
# FACT_PRICE_FIELDS), as the page names them.
FIELD_TEXT = {
    "open": "名單日開盤",
    "high": "名單日最高",
    "low": "名單日最低",
    "close": "名單日收盤",
    "ma5": "5 日均線",
    "ma10": "10 日均線",
    "ma20": "20 日均線",
    "ma60": "60 日均線",
    "high_20": "20 日高點",
    "low_20": "20 日低點",
    "high_60": "60 日高點",
    "low_60": "60 日低點",
    "high_240": "240 日高點",
    "low_240": "240 日低點",
    "volume_node_60.low": "60 日量密集區下緣",
    "volume_node_60.high": "60 日量密集區上緣",
    "limit_up": "漲停",
    "limit_down": "跌停",
}
LEVEL_TEXT = {
    "entry.low": "進場下緣",
    "entry.high": "進場上緣",
    "stop": "停損",
    "target_1": "目標一",
    "target_2": "目標二",
}


def taipei_today(now: datetime | None = None) -> date:
    """Today in Taipei from naive UTC NOW (default the clock)."""

    moment = (now or utcnow()).replace(tzinfo=timezone.utc)
    return moment.astimezone(TAIPEI).date()


def reason_text(reason: str | None, kind: str = HOLD) -> str:
    if kind == SHORT and reason in SHORT_REASON_TEXT:
        return SHORT_REASON_TEXT[reason]
    return REASON_TEXT.get(reason or "", OTHER_REASON)


def missing_text(kind: str = HOLD) -> str:
    """「尚無 AI 短線名單（每個交易日 08:21 開盤前產出）」."""

    return f"尚無 {TITLES[kind]}（每個交易日 08:21 開盤前產出）"


def also_text(kind: str, rank: int, day: date | None = None) -> str:
    """「也在持有 #2」: the pick is rank RANK of the KIND list too; 「也在持有 #2（11/26）」
    when that list is of another day DAY than this one (as 今日名單 #n, UI_COPY_SPEC §10)."""

    text = f"也在{KIND_TEXT[kind]} #{rank}"
    return f"{text}（{short_day(day)}）" if day else text


def horizon_text(end: date) -> str:
    """「短線到期 12/10」: the short list's 5th session (docs/spec/ai_short.md)."""

    return f"短線到期 {short_day(end)}"


def short_day(day: date) -> str:
    return f"{day:%m/%d}"


def day_text(day: date) -> str:
    """「2026/11/27（五）」."""

    return f"{day:%Y/%m/%d}（{WEEKDAYS[day.weekday()]}）"


def _champion_version(kind: str = HOLD) -> str:
    """The running prompt version of KIND's list."""

    if kind == SHORT:
        from worker.ai_short_reading import PROMPT_VERSION as SHORT_VERSION

        return SHORT_VERSION
    from worker.ai_list_reading import PROMPT_VERSION

    return PROMPT_VERSION


def _utc(value: datetime | None) -> str | None:
    return value.replace(tzinfo=timezone.utc).isoformat() if value else None


def _rows(db: Session, kind: str, as_of: datetime | None = None):
    """KIND's champion rows; with AS_OF (naive UTC, a replay #1603), only those
    finished by then."""

    rows = select(AiListReading).where(
        AiListReading.list_kind == kind, AiListReading.role == CHAMPION
    )
    if as_of is not None:
        rows = rows.where(AiListReading.finished_at <= as_of)
    return rows


def _running_first(kind: str = HOLD):
    """The running prompt version's rows before an older version's of a day."""

    return case((AiListReading.prompt_version == _champion_version(kind), 0), else_=1)


def latest_session(
    db: Session, kind: str = HOLD, as_of: datetime | None = None
) -> date | None:
    rows = select(func.max(AiListReading.session_date)).where(
        AiListReading.list_kind == kind, AiListReading.role == CHAMPION
    )
    if as_of is not None:
        rows = rows.where(AiListReading.finished_at <= as_of)
    return db.scalar(rows)


def day_reading(
    db: Session, session_date: date, kind: str = HOLD, as_of: datetime | None = None
) -> AiListReading | None:
    """The day's reading: its done row (the running version's first), else its
    latest row, else None (of the rows finished by AS_OF when given)."""

    rows = _rows(db, kind, as_of).where(AiListReading.session_date == session_date)
    done = db.scalar(
        rows.where(AiListReading.status == DONE)
        .order_by(_running_first(kind), AiListReading.sequence, AiListReading.id)
        .limit(1)
    )
    if done is not None:
        return done
    return db.scalar(
        rows.order_by(desc(AiListReading.started_at), desc(AiListReading.id)).limit(1)
    )


def done_before(
    db: Session, session_date: date, kind: str = HOLD, as_of: datetime | None = None
) -> AiListReading | None:
    """The latest done reading of a session before SESSION_DATE, of any version
    (the running version's first on a day with both)."""

    return db.scalar(
        _rows(db, kind, as_of)
        .where(
            AiListReading.session_date < session_date,
            AiListReading.status == DONE,
        )
        .order_by(
            desc(AiListReading.session_date),
            _running_first(kind),
            AiListReading.sequence,
            AiListReading.id,
        )
        .limit(1)
    )


def failure_text(
    failed_day: date, today: date, reason: str | None, kind: str = HOLD
) -> str:
    """「今天的 AI 持有名單沒有產出：呼叫逾時」 (another day: 「11/27 的 AI 持有名單…」)."""

    who = "今天" if failed_day == today else f"{short_day(failed_day)} "
    return f"{who}的 {TITLES[kind]}沒有產出：{reason_text(reason, kind)}"


def method_text(setup: str, basis: list[str], confidence: str) -> str:
    """「突破 · 技術面＞籌碼 · 把握中」: the codes in words only (DESIGN_SYSTEM)."""

    return " · ".join(
        [
            SETUP_TEXT.get(setup, "其他"),
            BASIS_JOIN.join(BASIS_TEXT.get(code, code) for code in basis),
            CONFIDENCE_TEXT.get(confidence, ""),
        ]
    )


# 同族群 (#1504): two picks or more of the same list in the same official
# industry or theme of the input snapshot (``input_json.candidates[].groups``,
# ``worker.premarket_input.groups_of``, as of the list date T).
GROUP_TYPE_TEXT = {"official_industry": "產業", "theme": "題材"}
GROUP_TYPE_ORDER = {"official_industry": 0, "theme": 1}
GROUP_SOURCE = "官方產業分類（證交所、櫃買中心公司基本資料）、題材表"
OVERLAP_LIMIT = 2
OVERLAP_HEAD = "同族群："
OVERLAP_NOTE = "同族群的股票常一起漲跌，曝險重疊，不是各自獨立的機會"
GROUPS_NO_DATA = "族群無資料"


def _ranks_text(ranks: list[int]) -> str:
    return "、".join(f"#{rank}" for rank in ranks)


def _group_label(group: dict[str, Any]) -> str:
    """「半導體業（產業）」."""

    kind = GROUP_TYPE_TEXT.get(str(group.get("type")))
    return f"{group.get('name')}（{kind}）" if kind else str(group.get("name"))


def group_overlap(
    picks: list[AiListPick], payload: dict[str, Any], list_date: date | None
) -> dict[str, Any]:
    """The groups of the input snapshot with OVERLAP_LIMIT picks or more of this list
    (#1504, docs/spec/ai_list.md 顯示): each group counted on its own (a pick of two
    groups is in both), groups with the same picks as one item (their names joined,
    the picks not counted twice); most picks first, then by ranks (the best first).  Every pick
    counts, levels shown or not.  A pick whose input item has no ``groups`` key is
    族群無資料, not a pick of no group (an empty list is)."""

    groups: dict[Any, dict[str, Any]] = {}
    members: dict[Any, list[AiListPick]] = {}
    no_data: list[AiListPick] = []
    for pick in sorted(picks, key=lambda row: row.rank):
        item = _input_item(payload, pick.symbol)
        if not isinstance(item.get("groups"), list):
            no_data.append(pick)
            continue
        for group in item["groups"]:
            if not isinstance(group, dict) or group.get("group_id") is None:
                continue
            key = group["group_id"]
            groups.setdefault(key, group)
            if pick not in members.setdefault(key, []):
                members[key].append(pick)
    merged: dict[tuple[int, ...], list[dict[str, Any]]] = {}
    for key, rows in members.items():
        if len(rows) >= OVERLAP_LIMIT:
            merged.setdefault(tuple(row.rank for row in rows), []).append(groups[key])
    items = []
    for ranks, same in merged.items():
        same.sort(
            key=lambda g: (GROUP_TYPE_ORDER.get(g.get("type"), 9), str(g["group_id"]))
        )
        rows = [pick for pick in picks if pick.rank in ranks]
        rows.sort(key=lambda row: row.rank)
        items.append(
            {
                "group_ids": [g["group_id"] for g in same],
                "names": [g.get("name") for g in same],
                "types": [g.get("type") for g in same],
                "ranks": list(ranks),
                "symbols": [row.symbol for row in rows],
                "count": len(ranks),
                "text": f"{'、'.join(_group_label(g) for g in same)}"
                f"{_ranks_text(list(ranks))}",
            }
        )
    items.sort(key=lambda entry: (-entry["count"], entry["ranks"]))
    parts = []
    if items:
        parts.append(
            f"{OVERLAP_HEAD}{'；'.join(entry['text'] for entry in items)}。{OVERLAP_NOTE}"
        )
    if no_data:
        parts.append(f"{GROUPS_NO_DATA}：{_ranks_text([row.rank for row in no_data])}")
    summary = None
    if items:
        summary = f"同族群 {len(items)} 組，曝險重疊"
    elif no_data:
        summary = f"{GROUPS_NO_DATA} {len(no_data)} 檔"
    return {
        "list_date": list_date.isoformat() if list_date else None,
        "source": GROUP_SOURCE if list_date else None,
        "items": items,
        "no_data_ranks": [row.rank for row in no_data],
        "no_data_symbols": [row.symbol for row in no_data],
        "text": "。".join(parts) if parts else None,
        # The fold's one line (the first screen, DESIGN_SYSTEM §4): 「同族群 2 組，曝險重疊」.
        "summary": summary,
    }


# 每筆風險額度 (#1508, docs/spec/ai_list.md 顯示): the lots a pick's levels make of
# the user's amount.  The entry is the zone's high (the most a share risks inside the
# zone), not reference_entry; whole lots of 1,000 shares, rounded down; no fee, tax,
# slippage or gap.  A conversion of the AI's levels, not an order.
LOT_SHARES = 1000
SIZING_LOTS = "lots"
SIZING_BELOW_ONE_LOT = "below_one_lot"
SIZING_UNSET_TEXT = "每筆風險額度：未設定（設定後依 AI 價位換算張數）"
SIZING_BASIS_TEXT = (
    "張數＝每筆風險額度 ÷（進場上緣 − 停損）÷ 1,000 股，無條件捨去到整張；"
    "以進場上緣計，進場區內成交、跌到停損時的虧損不超過額度。"
    "不含手續費、證交稅、滑價與跳空。"
    "張數只是 AI 價位的換算，不是交易指示"
)


def _yuan(value: int) -> str:
    return f"{value:,}"


def sizing_head(per_trade_risk: int | None) -> dict[str, Any]:
    """The list's 每筆風險額度 line: the amount, or 未設定."""

    return {
        "per_trade_risk": per_trade_risk,
        "text": f"每筆風險額度 {_yuan(per_trade_risk)} 元，依 AI 價位換算張數"
        if per_trade_risk is not None
        else SIZING_UNSET_TEXT,
        "basis_text": SIZING_BASIS_TEXT,
    }


def _decimal(value: Any) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def pick_sizing(
    levels: dict[str, Any] | None, per_trade_risk: int | None, symbol: str = ""
) -> dict[str, Any] | None:
    """The lots PER_TRADE_RISK makes of LEVELS (shown levels only): None without
    an amount or levels, or when a lot risks nothing (the checks rule it out:
    logged)."""

    if per_trade_risk is None or not levels:
        return None
    entry = levels.get("entry") if isinstance(levels.get("entry"), dict) else {}
    high = _decimal(entry.get("high"))
    stop = _decimal(levels.get("stop"))
    if high is None or stop is None:
        LOGGER.warning("ai_list sizing without entry high or stop symbol=%s", symbol)
        return None
    # Decimal, not float: 10.15 − 9.85 is 0.3 a share, 300 a lot, not 299.99….
    risk = int(((high - stop) * LOT_SHARES).to_integral_value(rounding=ROUND_CEILING))
    if risk <= 0:
        LOGGER.warning("ai_list sizing risk per lot <= 0 symbol=%s", symbol)
        return None
    lots = per_trade_risk // risk
    risk_text = f"每張風險 {_yuan(risk)} 元"
    return {
        "status": SIZING_LOTS if lots > 0 else SIZING_BELOW_ONE_LOT,
        "entry_price": float(high),
        "stop": float(stop),
        "risk_per_lot": risk,
        "lots": lots,
        "text": f"依每筆風險額度換算 {_yuan(lots)} 張（{risk_text}）"
        if lots > 0
        else f"每筆風險額度不足 1 張（{risk_text}）",
    }


def _input_item(payload: dict[str, Any], symbol: str) -> dict[str, Any]:
    return next(
        (s for s in payload.get("candidates") or [] if s.get("symbol") == symbol), {}
    )


def _price(value: Any) -> str:
    return f"{float(value):,.2f}"


def _multiple(value: float) -> str:
    if value == 0:
        return ""
    sign = "＋" if value > 0 else "−"
    return f" {sign}{abs(value):g} 倍 ATR"


def level_refs(check: dict[str, Any], facts: dict[str, Any]) -> list[str]:
    """Each level's base as words: 「進場下緣 233.00＝20 日高點（11/26）」."""

    out = []
    prices = check.get("prices") if isinstance(check, dict) else None
    for name in ("entry.low", "entry.high", "stop", "target_1", "target_2"):
        record = (prices or {}).get(name)
        if not isinstance(record, dict) or "price" not in record:
            continue
        field = str(record.get("ref") or "").split(":", 2)[-1]
        label = FIELD_TEXT.get(field)
        if label is None:
            continue
        fact: Any = facts
        for key in field.split("."):
            fact = fact.get(key) if isinstance(fact, dict) else None
        when = ""
        if isinstance(fact, dict) and fact.get("date"):
            when = f"（{short_day(date.fromisoformat(fact['date']))}）"
        multiple = float(record.get("atr_multiple") or 0)
        out.append(
            f"{LEVEL_TEXT[name]} {_price(record['price'])}＝{label}{when}{_multiple(multiple)}"
        )
    return out


def expired_text(sessions: int, until: date) -> str:
    return f"價位已過有效期（{sessions} 個交易日，至 {short_day(until)}）"


# 今日不適用 (#1148; the reasons of app.ai_list_score.open_check): the page's
# mark after the evening's check and the 09:00 Telegram (worker.intraday).
NOT_APPLICABLE_TEXT = "今日不適用"
OPEN_CHECK_TEXT = {
    "open_at_or_below_stop": "開盤在停損以下",
    "open_at_or_above_target": "開盤在目標一以上",
    "gap_above_entry_high": "開盤高於不追價上限",
}


def not_applicable_text(reason: str | None) -> str:
    """「今日不適用（開盤在停損以下）」."""

    return f"{NOT_APPLICABLE_TEXT}（{OPEN_CHECK_TEXT.get(reason or '', OTHER_REASON)}）"


def corporate_action_after(
    db: Session, instrument_id: int, after: date, through: date
) -> bool:
    """Whether a stored corporate action of the stock is dated after AFTER and on
    or before THROUGH: the list date's levels are then on another basis.

    Only what is stored: a day's ex-rights rows are written by that day's daily
    (``TWT48U_ALL``'s future rows are not), so on the morning of an ex-rights
    day its own action is not here yet; ``announced_actions.basis_changed`` also
    reads the exchanges' announcements (#1942).  A capital
    reduction (``capital_reduction``, #1347) is dated its resumption and
    written once the official reference price is published, which is before
    the resumption, so its morning already has it.
    """

    return (
        db.scalar(
            select(CorporateAction.id)
            .where(
                CorporateAction.instrument_id == instrument_id,
                CorporateAction.action_date > after,
                CorporateAction.action_date <= through,
            )
            .limit(1)
        )
        is not None
    )


def open_plans_of(db: Session, pick_ids: list[int]) -> dict[int, int]:
    """Each pick's plan that is not cancelled (``uq_tracking_plan_open_ai_pick``)."""

    if not pick_ids:
        return {}
    return {
        pick_id: plan_id
        for plan_id, pick_id in db.execute(
            select(TrackingPlan.id, TrackingPlan.ai_list_pick_id).where(
                TrackingPlan.ai_list_pick_id.in_(pick_ids),
                TrackingPlan.cancelled_at.is_(None),
            )
        )
    }


def shown_reading(db: Session, day: date, kind: str = HOLD) -> AiListReading | None:
    """The done reading the page shows for DAY: the day's own, else the latest
    done one before it (as ``view`` with ``session_date=DAY``)."""

    reading = day_reading(db, day, kind)
    if reading is not None and reading.status == DONE:
        return reading
    return done_before(db, day, kind)


def _shown(
    db: Session,
    kind: str,
    session_date: date | None,
    today: date,
    as_of: datetime | None = None,
) -> tuple[AiListReading | None, dict[str, Any] | None]:
    """The done reading ``view`` shows for KIND (None without one) and the
    failure of the day asked for (None when it has its own list)."""

    day = session_date or latest_session(db, kind, as_of)
    if day is None:
        return None, None
    reading = day_reading(db, day, kind, as_of)
    if reading is not None and reading.status == DONE:
        return reading, None
    reason = reading.reason if reading is not None else MISSING
    failure = {
        "session_date": day.isoformat(),
        "status": reading.status if reading is not None else MISSING,
        "reason": reason,
        "reason_text": reason_text(reason, kind),
        "text": failure_text(day, today, reason, kind),
    }
    return done_before(db, day, kind, as_of), failure


def _taipei_minute(value: datetime | None, day: date | None = None) -> str | None:
    """「08:23」: a naive UTC time on the Taipei clock; 「12/16 08:50」 when its
    Taipei date is not DAY (a list of DAY made on a later day)."""

    if value is None:
        return None
    local = value.replace(tzinfo=timezone.utc).astimezone(TAIPEI)
    if day is not None and local.date() != day:
        return local.strftime("%m/%d %H:%M")
    return local.strftime("%H:%M")


def send_cutoff(day: date) -> datetime:
    """DAY's 08:45 Taipei as naive UTC: the morning message's time (#728); a list
    finished after it was not in that message."""

    moment = datetime.combine(day, time(*SEND_CUTOFF), tzinfo=TAIPEI)
    return moment.astimezone(timezone.utc).replace(tzinfo=None)


def is_rerun(reading: AiListReading) -> bool:
    """A done list that was not the scheduler's morning run (#1603): run by hand or
    by a simulation, or finished after its day's 08:45."""

    if reading.trigger != SCHEDULER:
        return True
    return reading.finished_at is not None and reading.finished_at > send_cutoff(
        reading.session_date
    )


def stale_text(day: date) -> str:
    """「舊單，非今日訊號（12/14）」."""

    return f"{STALE_TEXT}（{short_day(day)}）"


def briefing(
    db: Session,
    kind: str,
    day: date,
    shown: AiListReading | None,
    as_of: datetime | None = None,
) -> dict[str, Any]:
    """KIND's state on DAY (#1603), one of BRIEFING_TEXT: DAY's own done list is
    ``new`` (with picks) or ``empty`` (none), or ``rerun`` when it was not the
    scheduler's run by 08:45 (``is_rerun``); without one, ``failed`` (its latest
    row failed or was rejected) or ``missing`` (no row).  SHOWN, the list the view
    shows, when it is not DAY's, is ``stale``: 「舊單，非今日訊號（MM/DD）」, never
    in DAY's section.  AS_OF (a replay) reads only the rows finished by then."""

    own = day_reading(db, day, kind, as_of)
    done = own is not None and own.status == DONE
    if done:
        count = db.scalar(
            select(func.count())
            .select_from(AiListPick)
            .where(AiListPick.reading_id == own.id)
        )
        if is_rerun(own):
            state = RERUN
        else:
            state = NEW if count else EMPTY
    else:
        count = None
        state = FAILED if own is not None else MISSING
    reason = None if done else (own.reason if own is not None else MISSING)
    text = BRIEFING_TEXT[state]
    if reason is not None:
        text = f"{text}：{reason_text(reason, kind)}"
    stale = None
    if shown is not None and shown.session_date != day:
        stale = {
            "session_date": shown.session_date.isoformat(),
            "text": stale_text(shown.session_date),
        }
    return {
        "day": day.isoformat(),
        "state": state,
        "state_text": BRIEFING_TEXT[state],
        "text": text,
        "reason": reason,
        "reason_text": reason_text(reason, kind) if reason is not None else None,
        "reading_id": own.id if own is not None else None,
        "status": own.status if own is not None else MISSING,
        "trigger": own.trigger if own is not None else None,
        "pick_count": count,
        "generated_at": _utc(own.finished_at) if done else None,
        "generated_text": _taipei_minute(own.finished_at, day) if done else None,
        "list_date": own.list_date.isoformat() if done else None,
        "stale": stale,
    }


def _horizon_end(reading: AiListReading) -> date | None:
    """A short list's last session (``checks_json.horizon_end``); None else."""

    value = (reading.checks_json or {}).get("horizon_end")
    try:
        return date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def _other_ranks(
    db: Session,
    kind: str,
    session_date: date | None,
    today: date,
    shown: date,
    as_of: datetime | None = None,
) -> tuple[str, date | None, dict[int, int]]:
    """The other list's kind, its date when it is not SHOWN (this list's session date),
    and each instrument's rank in it, as its view shows it (by instrument: a code can be
    on both exchanges).  The other list that cannot be read is no badge, not this list
    failing too (#1232 review 7395347741): logged, and empty."""

    other = HOLD if kind == SHORT else SHORT
    try:
        reading, _failure = _shown(db, other, session_date, today, as_of)
        if reading is None:
            return other, None, {}
        ranks = {
            instrument_id: rank
            for instrument_id, rank in db.execute(
                select(AiListPick.instrument_id, AiListPick.rank).where(
                    AiListPick.reading_id == reading.id
                )
            )
        }
    except Exception as error:  # noqa: BLE001 - any failure of the other list
        LOGGER.warning(
            "ai_list other list unreadable kind=%s error=%s",
            other,
            type(error).__name__,
        )
        return other, None, {}
    day = reading.session_date if reading.session_date != shown else None
    return other, day, ranks


def corporate_action_text(list_date: date) -> str:
    return (
        f"名單日後有除權息，價位以 {short_day(list_date)} 收盤為基準，"
        "今天的漲跌停與參考價可能不同"
    )


def _open_check(row: AiListOpenCheck | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "check_date": row.check_date.isoformat(),
        "status": row.status,
        "applicable": row.applicable,
        "reason": row.reason,
        "conditions": list(row.conditions_json or []),
        "source": row.bar_source,
        "text": not_applicable_text(row.reason) if row.applicable is False else None,
    }


def _pick(
    db: Session,
    pick: AiListPick,
    instrument: Instrument | None,
    payload: dict[str, Any],
    news: dict[int, dict[str, Any]],
    list_date: date,
    today: date,
    checks: dict[int, AiListOpenCheck],
    plans: dict[int, int],
    other: tuple[str, date | None, dict[int, int]],
    announced: AnnouncedActions,
    per_trade_risk: int | None = None,
) -> dict[str, Any]:
    from .announced_actions import basis_changed

    item = _input_item(payload, pick.symbol)
    other_kind, other_day, other_ranks = other
    other_rank = other_ranks.get(pick.instrument_id)
    facts = item.get("level_facts") or {}
    display = pick.display_levels_json
    until = pick.valid_until
    expired = until is not None and until < today
    # The input's flag (list date to the session) or an action stored or
    # announced since the list date, up to today (the input could not know it;
    # #1148, #1942).
    corporate = bool(facts.get("corporate_action_on_session")) or basis_changed(
        db, pick.instrument_id, list_date, today, announced
    )
    levels_status = "pass" if display else "fail"
    entry = (pick.levels_json or {}).get("entry") or {}
    shown = display if display and not expired else None
    return {
        "pick_id": pick.id,
        "rank": pick.rank,
        "symbol": pick.symbol,
        "exchange": instrument.exchange if instrument else item.get("exchange"),
        "name": instrument.name if instrument else item.get("name"),
        "instrument_type": instrument.instrument_type if instrument else None,
        "on_rule_list": pick.on_rule_list,
        "setup": pick.setup,
        "setup_text": SETUP_TEXT.get(pick.setup, "其他"),
        "basis": list(pick.basis_json or []),
        "basis_text": BASIS_JOIN.join(
            BASIS_TEXT.get(code, code) for code in pick.basis_json or []
        ),
        "confidence": pick.confidence,
        "confidence_text": CONFIDENCE_TEXT.get(pick.confidence, ""),
        "method_text": method_text(
            pick.setup, list(pick.basis_json or []), pick.confidence
        ),
        "levels_status": levels_status,
        # Only levels that passed every check, and not past their validity.
        "levels": shown,
        "levels_text": None if display else LEVELS_FAILED_TEXT,
        "risk_reward": pick.risk_reward if display else None,
        "valid_sessions": pick.valid_sessions,
        "valid_until": until.isoformat() if until else None,
        "expired": bool(display) and expired,
        "expired_text": expired_text(pick.valid_sessions, until)
        if display and expired and until
        else None,
        "corporate_action_on_session": corporate,
        "corporate_action_text": corporate_action_text(list_date)
        if corporate and display and not expired
        else None,
        "entry_condition": entry.get("condition") if display else None,
        "exit_conditions": _reasons(pick.exit_conditions_json, news),
        "reasons": _reasons(pick.reasons_json, news),
        "level_refs": level_refs(pick.levels_check_json or {}, facts)
        if display and not expired
        else [],
        # Today's 今日不適用 check (the evening's official bar; null before it).
        "open_check": _open_check(checks.get(pick.id)) if display else None,
        "open_plan_id": plans.get(pick.id),
        # The lots of the user's 每筆風險額度 (#1508); null without it or levels.
        "sizing": pick_sizing(shown, per_trade_risk, pick.symbol),
        # The input snapshot's groups (#1504); null when the item has no groups key.
        "groups": item.get("groups") if isinstance(item.get("groups"), list) else None,
        # In the other list as it is shown too (#1223 Q11 A): 「也在持有 #2」.
        "also_in": {
            "kind": other_kind,
            "rank": other_rank,
            "session_date": other_day.isoformat() if other_day else None,
            "text": also_text(other_kind, other_rank, other_day),
        }
        if other_rank is not None
        else None,
    }


def _head(kind: str) -> dict[str, Any]:
    return {
        "kind": kind,
        "title": TITLES[kind],
        "mark": MARK,
        "note": SHORT_NOTE if kind == SHORT else None,
    }


def _empty(
    kind: str,
    version: str,
    today: date,
    failure: dict[str, Any] | None,
    per_trade_risk: int | None = None,
    state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "status": MISSING,
        **_head(kind),
        "today": today.isoformat(),
        "briefing": state,
        "session_date": None,
        "list_date": None,
        "is_today": False,
        "prompt_version": version,
        "llm_model": None,
        "finished_at": None,
        "failure": failure,
        "missing_text": missing_text(kind),
        "horizon_end": None,
        "horizon_text": None,
        "market": None,
        "sectors": [],
        "group_overlap": group_overlap([], {}, None),
        "sizing": sizing_head(per_trade_risk),
        "picks": [],
        "empty_reason": None,
        "empty_text": None,
        "data_gaps": [],
        "input_gaps": [],
    }


def view(
    db: Session,
    session_date: date | None = None,
    today: date | None = None,
    kind: str = HOLD,
    per_trade_risk: int | None = None,
    as_of: datetime | None = None,
) -> dict[str, Any]:
    """KIND's AI list (``short`` or ``hold``) of SESSION_DATE (default the latest
    session with a row of KIND), or the latest done one of KIND before it with
    ``failure`` (Q1-5 A); ``status=missing`` without any done list of KIND.
    PER_TRADE_RISK (the page's 每筆風險額度, #1508) adds each pick's lots.
    ``briefing`` is the day's state (#1603): of SESSION_DATE, else of TODAY, so a
    list of the day before is ``stale`` until today's is made.  AS_OF (naive UTC,
    the message's replay) reads only the lists finished by then."""

    # announced_actions imports this module.
    from .announced_actions import AnnouncedActions

    if kind not in KINDS:
        raise ValueError(f"unknown list kind: {kind}")
    version = _champion_version(kind)
    today = today or taipei_today()
    reading, failure = _shown(db, kind, session_date, today, as_of)
    # The state of the day asked for, else of today (#1603): the latest list is
    # yesterday's before today's is made, and that one is stale.
    state = briefing(db, kind, session_date or today, reading, as_of)
    if reading is None:
        return _empty(kind, version, today, failure, per_trade_risk, state)
    payload = reading.input_json or {}
    output = reading.output_json or {}
    news = _news_index(payload)
    market = output.get("market") or {}
    picks = list(
        db.scalars(
            select(AiListPick)
            .where(AiListPick.reading_id == reading.id)
            .order_by(AiListPick.rank)
        )
    )
    instruments = {
        row.id: row
        for row in db.scalars(
            select(Instrument).where(
                Instrument.id.in_([pick.instrument_id for pick in picks])
            )
        )
    }
    ids = [pick.id for pick in picks]
    checks = {
        row.pick_id: row
        for row in db.scalars(
            select(AiListOpenCheck)
            .where(
                AiListOpenCheck.pick_id.in_(ids),
                AiListOpenCheck.check_date == today,
            )
            .order_by(AiListOpenCheck.id)
        )
    }
    plans = open_plans_of(db, ids)
    announced = AnnouncedActions(db, as_of)
    other = _other_ranks(db, kind, session_date, today, reading.session_date, as_of)
    horizon = _horizon_end(reading) if kind == SHORT else None
    basis = list(
        reading.market_method_json or market.get("method", {}).get("basis") or []
    )
    return {
        "status": DONE,
        **_head(kind),
        "today": today.isoformat(),
        "session_date": reading.session_date.isoformat(),
        "list_date": reading.list_date.isoformat(),
        "is_today": reading.session_date == today,
        "briefing": state,
        "reading_id": reading.id,
        "input_hash": reading.input_hash,
        "prompt_version": reading.prompt_version,
        "llm_model": reading.llm_model,
        "model_alias": reading.model_alias,
        "pool_phase": reading.pool_phase,
        "cutoff_at": _utc(reading.cutoff_at),
        "finished_at": _utc(reading.finished_at),
        "failure": failure,
        "missing_text": None,
        "horizon_end": horizon.isoformat() if horizon else None,
        "horizon_text": horizon_text(horizon) if horizon else None,
        "market": {
            "stance": market.get("stance"),
            "stance_text": STANCE_TEXT.get(market.get("stance"), ""),
            "confidence": market.get("confidence"),
            "confidence_text": CONFIDENCE_TEXT.get(market.get("confidence"), ""),
            "basis": basis,
            "basis_text": BASIS_JOIN.join(
                MARKET_BASIS_TEXT.get(code, code) for code in basis
            ),
            "reasons": _reasons(market.get("reasons"), news),
        }
        if market
        else None,
        "sectors": [
            {
                "group_id": sector.get("group_id"),
                "name": sector.get("name"),
                "direction": sector.get("direction"),
                "direction_text": DIRECTION_TEXT.get(sector.get("direction"), ""),
                "reasons": _reasons(sector.get("reasons"), news),
            }
            for sector in output.get("sectors") or []
        ],
        # 同族群 (#1504): the picks of this list in the same group, as of its list date.
        "group_overlap": group_overlap(picks, payload, reading.list_date),
        "sizing": sizing_head(per_trade_risk),
        "picks": [
            _pick(
                db,
                pick,
                instruments.get(pick.instrument_id),
                payload,
                news,
                reading.list_date,
                today,
                checks,
                plans,
                other,
                announced,
                per_trade_risk,
            )
            for pick in picks
        ],
        "empty_reason": output.get("empty_reason") if not picks else None,
        "empty_text": f"{EMPTY_TEXT}{output.get('empty_reason') or OTHER_REASON}"
        if not picks
        else None,
        "data_gaps": [
            (gap.get("text") or "").strip()
            for gap in output.get("data_gaps") or []
            if isinstance(gap, dict) and (gap.get("text") or "").strip()
        ],
        "input_gaps": input_gaps(payload),
    }
