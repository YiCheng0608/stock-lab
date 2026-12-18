"""早報資訊區「盤前資金流向」的計算（``briefing_flow_v1``，Issue #1605）。

Read only: it reads what the daily and the 08:15 AI lists stored and writes nothing.
The preview (``worker.cli notify --preview-flow``, ``worker.briefing_flow_text``)
prints it beside the day's real message; the 08:45 send does not read it.
Definitions: docs/spec/briefing_flow.md.

For a session date D (the morning of the message), T is the last TAIEX session
before D (the data date of the evening's pools and of the AI lists' list date):

- 市場環境: ``app.market_overview.market_overview`` of T (each exchange's index,
  advancers / decliners / unchanged, turnover, from the exchange's summary) and the
  overnight US indexes of D (``foreign_indices``, as the message).
- 族群資金流: for each active ``official_industry`` group and each ``theme`` group
  (two boards, never mixed), the members' turnover (``market_bars.turnover`` with
  ``turnover_status=available``) over all stock / ipo turnover of the day; T's share
  against the mean share of the 5 sessions before T, in percentage points.
- 相對強度: the members' equal-weight 1- and 5-session return (on T's price basis,
  ``app.candidate_pool.load_bars``) minus TAIEX's; 族群廣度: members up / down / flat
  on T.
- 升溫／退潮: 升溫 when the share rose and the 5-session relative strength is above 0,
  退潮 when both are below 0, 分歧 otherwise; 無資料 when either is missing.
- 熱門族群: the first ``TOP_GROUPS`` of each board by the stored rank of T
  (``hot_group_v1`` ``group_daily_scores`` for industries, ``theme_heat_v1`` for
  themes), with the rank of 5 sessions before.
- 代表股: each hot group's ``REPRESENTATIVES`` members with the largest turnover on T,
  each with its status in today's two AI lists (``status_of``).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Iterable, Mapping, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.theme_heat import THEME_HEAT_VERSION

VERSION = "briefing_flow_v1"
SPEC = "docs/spec/briefing_flow.md"
TOP_GROUPS = 5
REPRESENTATIVES = 3
MOVERS = 3
PRIOR_SESSIONS = 5  # the share's base and the 5-session return
MIN_MEMBERS = 3  # members with a 1-session return, for a group's figures
INSTRUMENT_TYPES = ("stock", "ipo")
INDUSTRY = "industry"
THEME = "theme"
BOARDS = (INDUSTRY, THEME)
GROUP_TYPES = {INDUSTRY: "official_industry", THEME: "theme"}
BOARD_LABELS = {INDUSTRY: "產業（官方產業別）", THEME: "跨業題材（題材表）"}
RANK_SOURCES = {INDUSTRY: "hot_group_v1", THEME: THEME_HEAT_VERSION}

SHORT = "short"
HOLD = "hold"
KINDS = (SHORT, HOLD)
KIND_LABELS = {SHORT: "短線", HOLD: "波段"}
POOL_LABELS = {SHORT: "短線池", HOLD: "候選池"}

# The statuses of a stock in a list (docs/spec/briefing_flow.md「名單狀態」).
SELECTED = "selected"
OUTSIDE = "outside_pool"
CAPPED = "cap"
RANKED = "ranked"
RISK = "risk"
LEVELS = "levels"
NO_DATA = "no_data"
STATUS_LABELS = {
    SELECTED: "入選",
    OUTSIDE: "候選池外",
    CAPPED: "限額",
    RANKED: "排序",
    RISK: "風險",
    LEVELS: "價位失效",
    NO_DATA: "無資料",
}
CAP_REASONS = ("cap", "theme_cap")
RISK_CHECKS = ("risk_reward_below_min",)

WARMING = "warming"
COOLING = "cooling"
MIXED = "mixed"
TREND_LABELS = {WARMING: "升溫", COOLING: "退潮", MIXED: "分歧", NO_DATA: "無資料"}

# The lists' 「狀態」 (今日新單、今日無推薦、補跑、今日失敗、今日未產出) is #1603's
# ``app.ai_list.briefing`` of D, as the 08:45 message's state line reads it.


# --- the pure parts --------------------------------------------------------------------


def _mean(values: Iterable[float | None]) -> float | None:
    kept = [value for value in values if value is not None]
    return sum(kept) / len(kept) if kept else None


def _ret(closes: Sequence[float | None], back: int) -> float | None:
    """The return of the last close over the close BACK sessions earlier."""

    if len(closes) <= back:
        return None
    now, then = closes[-1], closes[-1 - back]
    if now is None or then is None or then <= 0:
        return None
    return now / then - 1


def shares(
    turnover: Mapping[int, Sequence[float | None]],
    members: Iterable[int],
    totals: Sequence[float | None],
) -> list[float | None]:
    """The members' share of the day's total turnover, per session. A member without
    an available turnover that day adds nothing (it is no 0 that was measured: the
    count of such members is ``turnover_missing``); a day without a total is None."""

    ids = list(members)
    out: list[float | None] = []
    for k, total in enumerate(totals):
        if not total:
            out.append(None)
            continue
        values = [turnover.get(i, [None] * len(totals))[k] for i in ids]
        out.append(sum(value for value in values if value is not None) / total)
    return out


def trend(share_change: float | None, rs_5d: float | None) -> str:
    if share_change is None or rs_5d is None:
        return NO_DATA
    if share_change > 0 and rs_5d > 0:
        return WARMING
    if share_change < 0 and rs_5d < 0:
        return COOLING
    return MIXED


@dataclass(frozen=True)
class GroupFlow:
    group_id: str
    board: str
    name: str
    members: int
    with_return: int
    share: float | None
    prior_share: float | None
    share_change: float | None  # percentage points
    return_1d: float | None
    return_5d: float | None
    rs_1d: float | None
    rs_5d: float | None
    up: int
    down: int
    flat: int
    trend: str
    turnover_missing: int


def group_flow(
    group_id: str,
    board: str,
    name: str,
    members: Sequence[int],
    closes: Mapping[int, Sequence[float | None]],
    turnover: Mapping[int, Sequence[float | None]],
    totals: Sequence[float | None],
    index_closes: Sequence[float | None],
) -> GroupFlow:
    """One group's figures over the sessions (oldest first, T last)."""

    day_shares = shares(turnover, members, totals)
    share = day_shares[-1] if day_shares else None
    prior = _mean(day_shares[:-1]) if len(day_shares) > 1 else None
    if prior is not None and any(value is None for value in day_shares[:-1]):
        prior = None  # a base with a missing day is no base
    change = None if share is None or prior is None else (share - prior) * 100
    r1 = {i: _ret(closes.get(i, []), 1) for i in members}
    r5 = {i: _ret(closes.get(i, []), PRIOR_SESSIONS) for i in members}
    with_return = sum(1 for value in r1.values() if value is not None)
    ret_1d = _mean(r1.values()) if with_return >= MIN_MEMBERS else None
    with_5d = sum(1 for value in r5.values() if value is not None)
    ret_5d = _mean(r5.values()) if with_5d >= MIN_MEMBERS else None
    index_1d = _ret(index_closes, 1)
    index_5d = _ret(index_closes, PRIOR_SESSIONS)
    rs_1d = None if ret_1d is None or index_1d is None else ret_1d - index_1d
    rs_5d = None if ret_5d is None or index_5d is None else ret_5d - index_5d
    # Members with T's close but no available turnover on T (one halted on T is none).
    missing = sum(
        1
        for i in members
        if (turnover.get(i) or [None])[-1] is None
        and (closes.get(i) or [None])[-1] is not None
    )
    return GroupFlow(
        group_id=group_id,
        board=board,
        name=name,
        members=len(members),
        with_return=with_return,
        share=share,
        prior_share=prior,
        share_change=change,
        return_1d=ret_1d,
        return_5d=ret_5d,
        rs_1d=rs_1d,
        rs_5d=rs_5d,
        up=sum(1 for value in r1.values() if value is not None and value > 0),
        down=sum(1 for value in r1.values() if value is not None and value < 0),
        flat=sum(1 for value in r1.values() if value == 0),
        trend=trend(change, rs_5d),
        turnover_missing=missing,
    )


@dataclass(frozen=True)
class Pick:
    rank: int
    levels_ok: bool
    problems: tuple[str, ...] = ()


@dataclass(frozen=True)
class PoolItem:
    phase: str
    selected: bool
    reject_reason: str | None
    rank: int | None


@dataclass
class ListContext:
    """What one kind's list of D stored: the reading, its picks, the stocks its input
    had and the pool items of its list date (None: not read or not stored)."""

    kind: str
    status: str  # done | failed | rejected | missing | error
    reason: str | None = None
    reason_text: str | None = None  # #1603's wording of REASON, when read
    reading_id: int | None = None
    list_date: date | None = None
    prompt_version: str | None = None
    pool_versions: tuple[str, ...] = ()
    picks: dict[int, Pick] = field(default_factory=dict)
    input_symbols: set[tuple[str, str]] | None = None
    pool: dict[int, list[PoolItem]] | None = None
    pool_run_ids: tuple[int, ...] = ()
    pool_note: str | None = None  # why no pool was read, when there is a reason


@dataclass(frozen=True)
class Status:
    code: str
    detail: str = ""

    @property
    def label(self) -> str:
        return STATUS_LABELS[self.code]


def status_of(
    context: ListContext, instrument_id: int, exchange: str, symbol: str
) -> Status:
    """The stock's status in the list (docs/spec/briefing_flow.md「名單狀態」), read
    from the stored rows only; whatever is not stored is 無資料, never a guess."""

    done = context.status == "done"
    why = context.reason_text or context.reason or context.status
    unmade = Status(NO_DATA, f"今天名單未產出（{why}）")
    pick = context.picks.get(instrument_id) if done else None
    if pick is not None:
        if pick.levels_ok:
            return Status(SELECTED, f"第 {pick.rank} 名")
        risk = [p for p in pick.problems if p in RISK_CHECKS]
        if risk:
            return Status(RISK, f"第 {pick.rank} 名，價位未顯示（{','.join(risk)}）")
        problems = ",".join(pick.problems) or "unknown"
        return Status(LEVELS, f"第 {pick.rank} 名，價位未通過核對（{problems}）")
    # The pool's answer (outside, capped) does not depend on the AI: a failed list's
    # input still names its pool, so those two are read on a failed day too.
    if context.pool is None:
        if not done:
            return unmade
        return Status(
            NO_DATA,
            context.pool_note
            or f"{context.list_date} 沒有{POOL_LABELS[context.kind]}紀錄",
        )
    items = context.pool.get(instrument_id)
    if not items:
        return Status(OUTSIDE, f"{POOL_LABELS[context.kind]}沒有收它")
    if any(item.selected for item in items):
        if not done:
            return unmade
        if context.input_symbols is None:
            return Status(NO_DATA, "讀不到判讀的輸入")
        if (exchange, symbol) in context.input_symbols:
            ranks = [item.rank for item in items if item.selected and item.rank]
            where = f"池內第 {ranks[0]} 名" if ranks else "池內"
            return Status(RANKED, f"{where}，AI 未挑")
        return Status(NO_DATA, "入池但判讀輸入沒有它")
    reasons = sorted({item.reject_reason for item in items if item.reject_reason})
    if reasons and all(reason in CAP_REASONS for reason in reasons):
        return Status(CAPPED, "／".join(reasons))
    if not done:
        return unmade
    return Status(NO_DATA, "沒入選但沒有記原因")


# --- the database reads ----------------------------------------------------------------


def taiex_sessions(db: Session, before: date, count: int) -> list[tuple[date, float]]:
    """The last COUNT TAIEX sessions before BEFORE (oldest first), with the close."""

    from app.theme_heat import index_sessions

    rows = [row for row in index_sessions(db, before) if row[0] < before]
    return rows[-count:]


def _group_rows(db: Session, day: date) -> dict[str, dict[str, Any]]:
    from app.models import GroupMembership, Instrument, ThemeGroup

    rows = db.execute(
        select(
            ThemeGroup.id,
            ThemeGroup.group_type,
            ThemeGroup.name,
            ThemeGroup.display_name_zh,
            GroupMembership.instrument_id,
        )
        .join(GroupMembership, GroupMembership.group_id == ThemeGroup.id)
        .join(Instrument, Instrument.id == GroupMembership.instrument_id)
        .where(
            ThemeGroup.active.is_(True),
            ThemeGroup.group_type.in_(tuple(GROUP_TYPES.values())),
            GroupMembership.role == "member",
            GroupMembership.valid_from <= day,
            (GroupMembership.valid_to.is_(None)) | (GroupMembership.valid_to >= day),
            Instrument.instrument_type.in_(INSTRUMENT_TYPES),
        )
    ).all()
    board_of = {value: key for key, value in GROUP_TYPES.items()}
    groups: dict[str, dict[str, Any]] = {}
    for group_id, group_type, name, display, instrument_id in rows:
        group = groups.setdefault(
            group_id,
            {
                "board": board_of[group_type],
                "name": (display or "").strip() or name,
                "members": set(),
            },
        )
        group["members"].add(instrument_id)
    return groups


def _turnover(
    db: Session, sessions: Sequence[date]
) -> tuple[dict[int, list[float | None]], list[float | None]]:
    """Each stock / ipo's available turnover per session and the day's total."""

    from app.models import Instrument, MarketBar

    position = {day: k for k, day in enumerate(sessions)}
    out: dict[int, list[float | None]] = {}
    totals: list[float | None] = [None] * len(sessions)
    for instrument_id, day, turnover, status in db.execute(
        select(
            MarketBar.instrument_id,
            MarketBar.trading_date,
            MarketBar.turnover,
            MarketBar.turnover_status,
        )
        .join(Instrument, Instrument.id == MarketBar.instrument_id)
        .where(
            Instrument.instrument_type.in_(INSTRUMENT_TYPES),
            MarketBar.trading_date >= sessions[0],
            MarketBar.trading_date <= sessions[-1],
        )
    ):
        k = position.get(day)
        if k is None or status != "available" or turnover is None:
            continue
        out.setdefault(instrument_id, [None] * len(sessions))[k] = float(turnover)
        totals[k] = (totals[k] or 0.0) + float(turnover)
    return out, totals


def _ranks(db: Session, board: str, day: date) -> dict[str, int]:
    """The stored rank of each group of BOARD on DAY (none: not stored)."""

    from app.models import GroupDailyScore, ThemeGroup, ThemeHeatScore

    if board == THEME:
        rows = db.execute(
            select(ThemeHeatScore.group_id, ThemeHeatScore.rank).where(
                ThemeHeatScore.trading_date == day,
                ThemeHeatScore.version == THEME_HEAT_VERSION,
                ThemeHeatScore.rank.is_not(None),
            )
        )
    else:
        rows = db.execute(
            select(GroupDailyScore.group_id, GroupDailyScore.rank)
            .join(ThemeGroup, ThemeGroup.id == GroupDailyScore.group_id)
            .where(
                GroupDailyScore.trading_date == day,
                GroupDailyScore.rank.is_not(None),
                ThemeGroup.group_type == GROUP_TYPES[INDUSTRY],
            )
        )
    return {group_id: rank for group_id, rank in rows}


def _input_symbols(payload: Mapping[str, Any] | None) -> set[tuple[str, str]] | None:
    candidates = (payload or {}).get("candidates")
    if not isinstance(candidates, list):
        return None
    return {
        (item.get("exchange") or "", item.get("symbol") or "")
        for item in candidates
        if isinstance(item, dict)
    }


def _pool_run_ids(payload: Mapping[str, Any] | None) -> tuple[int, ...]:
    """The pool runs the reading's input names (``pool``'s run ids), when it does."""

    pool = (payload or {}).get("pool")
    if not isinstance(pool, dict):
        return ()
    ids = [pool.get("evening_run_id"), pool.get("morning_run_id")]
    return tuple(i for i in ids if isinstance(i, int) and not isinstance(i, bool))


def list_context(
    db: Session, day: date, kind: str, as_of: datetime | None = None
) -> ListContext:
    """KIND's list of DAY as stored (``app.ai_list.day_reading``: the day's done
    reading, else its latest row), its picks and the pool of its list date."""

    from app.ai_list import day_reading
    from app.candidate_pool import CANDIDATE_POOL_VERSIONS, stored_run
    from app.models import AiListPick, CandidatePoolItem
    from app.short_pool import SHORT_POOL_VERSIONS

    versions = SHORT_POOL_VERSIONS if kind == SHORT else CANDIDATE_POOL_VERSIONS
    try:
        reading = day_reading(db, day, kind, as_of)
    except Exception as exc:  # the preview shows the others without it
        db.rollback()
        return ListContext(kind, "error", type(exc).__name__, pool_versions=versions)
    if reading is None:
        return ListContext(kind, "missing", "no_reading", pool_versions=versions)
    context = ListContext(
        kind=kind,
        status=reading.status,
        reason=reading.reason,
        reading_id=reading.id,
        list_date=reading.list_date,
        prompt_version=reading.prompt_version,
        pool_versions=versions,
    )
    if reading.status == "done":
        for pick in db.scalars(
            select(AiListPick).where(AiListPick.reading_id == reading.id)
        ):
            problems = tuple(
                str(problem.get("check"))
                for problem in (pick.levels_check_json or {}).get("problems") or []
                if isinstance(problem, dict)
            )
            context.picks[pick.instrument_id] = Pick(
                pick.rank, pick.display_levels_json is not None, problems
            )
    payload = reading.input_json or {}
    context.input_symbols = _input_symbols(payload)
    run_ids = _pool_run_ids(payload)
    if not run_ids and reading.list_date is not None:
        # The input names no run: the list date's runs, but only those computed by
        # the reading's input cutoff (a pool rerun later is one the AI never saw;
        # ai_short_input._pool_run's rule).
        runs = [
            stored_run(db, reading.list_date, phase, versions)
            for phase in ("evening", "morning")
        ]
        run_ids = tuple(
            run.id
            for run in runs
            if run is not None
            and run.computed_at is not None
            and reading.cutoff_at is not None
            and run.computed_at <= reading.cutoff_at
        )
        if not run_ids and any(run is not None for run in runs):
            context.pool_note = "判讀時還沒有池的紀錄（池是之後才算的）"
    context.pool_run_ids = run_ids
    if not run_ids:
        return context
    pool: dict[int, list[PoolItem]] = {}
    for item in db.scalars(
        select(CandidatePoolItem).where(CandidatePoolItem.run_id.in_(run_ids))
    ):
        pool.setdefault(item.instrument_id, []).append(
            PoolItem(item.phase, bool(item.selected), item.reject_reason, item.rank)
        )
    context.pool = pool
    return context


def us_indexes(db: Session, day: date) -> list[dict[str, Any]]:
    """The message's 隔夜美股 of DAY (``app.market_overview.foreign_indices``), without
    a close after the US session DAY expects: replaying an earlier day must not show
    a close that came later (``foreign_indices`` reads the latest bar, #1626). Cut by
    the close's date only: ``market_bars.collected_at`` is the last capture's time (a
    recapture moves it), not when the close first came, so it cannot cut a replay."""

    from app.market_overview import expected_us_session, foreign_indices

    expected = expected_us_session(day)
    return [
        _us_until(db, index, expected)
        if index.get("status") == "available"
        and index.get("trading_date", "") > expected.isoformat()
        else index
        for index in foreign_indices(db, day.isoformat())
    ]


def _us_until(db: Session, index: dict[str, Any], expected: date) -> dict[str, Any]:
    from app.domain import US_INDEXES
    from app.market_overview import _closed_dates, _freshness, _quality_rows
    from app.models import Instrument, MarketBar

    bars = list(
        db.scalars(
            select(MarketBar)
            .join(Instrument, Instrument.id == MarketBar.instrument_id)
            .where(
                Instrument.exchange == index["exchange"],
                Instrument.symbol == index["symbol"],
                MarketBar.trading_date <= expected,
            )
            .order_by(MarketBar.trading_date.desc())
            .limit(2)
        )
    )
    base = {key: index[key] for key in ("exchange", "symbol", "name", "series_id")}
    if not bars:
        return {
            **base,
            "status": "unavailable",
            "reason": "not_collected",
            "expected_date": expected.isoformat(),
        }
    latest, previous = bars[0], (bars[1] if len(bars) > 1 else None)
    series = next(s for s in US_INDEXES if s.symbol == index["symbol"])
    change = change_pct = None
    if previous is not None and previous.close:
        change = round(latest.close - previous.close, 4)
        change_pct = round(change / previous.close, 6)
    closed = _closed_dates(_quality_rows(db, series))
    return {
        **index,
        "trading_date": latest.trading_date.isoformat(),
        "freshness": _freshness(latest.trading_date, expected, closed),
        "close": latest.close,
        "change": change,
        "change_pct": change_pct,
        "previous_trading_date": previous.trading_date.isoformat()
        if previous
        else None,
        "source": {
            **(index.get("source") or {}),
            "data_as_of": latest.trading_date.isoformat(),
            "raw_payload_id": latest.raw_payload_id,
            "collected_at": None,
        },
        "capped_at": expected.isoformat(),
    }


def _instruments(db: Session, ids: Iterable[int]) -> dict[int, Any]:
    from app.models import Instrument

    ids = sorted(set(ids))
    if not ids:
        return {}
    return {
        row.id: row
        for row in db.scalars(select(Instrument).where(Instrument.id.in_(ids)))
    }


def _flow_dict(flow: GroupFlow) -> dict[str, Any]:
    return {
        "group_id": flow.group_id,
        "name": flow.name,
        "members": flow.members,
        "with_return": flow.with_return,
        "share": flow.share,
        "prior_share": flow.prior_share,
        "share_change_pp": flow.share_change,
        "return_1d": flow.return_1d,
        "return_5d": flow.return_5d,
        "rs_1d": flow.rs_1d,
        "rs_5d": flow.rs_5d,
        "breadth": {"up": flow.up, "down": flow.down, "flat": flow.flat},
        "trend": flow.trend,
        "turnover_missing": flow.turnover_missing,
    }


def compute(db: Session, day: date, as_of: datetime | None = None) -> dict[str, Any]:
    """The section of session date DAY (docs/spec/briefing_flow.md). AS_OF (naive
    UTC, the preview's --now) reads only the lists finished by then, as the
    message's replay (#1603)."""

    from app.candidate_pool import load_bars
    from app.market_overview import market_overview

    sessions_close = taiex_sessions(db, day, PRIOR_SESSIONS + 1)
    lists = {kind: list_context(db, day, kind, as_of) for kind in KINDS}
    out: dict[str, Any] = {
        "version": VERSION,
        "spec": SPEC,
        "session_date": day.isoformat(),
        "data_date": None,
        "sessions": [],
        "market": None,
        "us": us_indexes(db, day),
        "boards": {},
        "lists": {},
        "empty_reason": None,
    }
    for kind, context in lists.items():
        brief = _briefing(db, kind, day, as_of)
        if brief is not None and context.status != "done":
            context.reason_text = brief.get("reason_text")
        out["lists"][kind] = {**_list_dict(context), "briefing": brief}
    if len(sessions_close) < PRIOR_SESSIONS + 1:
        out["empty_reason"] = "taiex_history_short"
        return out
    sessions = [row[0] for row in sessions_close]
    index_closes = [row[1] for row in sessions_close]
    t = sessions[-1]
    out["data_date"] = t.isoformat()
    out["sessions"] = [s.isoformat() for s in sessions]
    out["market"] = market_overview(db, t.isoformat())["exchanges"]
    groups = _group_rows(db, t)
    turnover, totals = _turnover(db, sessions)
    ids = set().union(*(g["members"] for g in groups.values())) if groups else set()
    bars = load_bars(db, ids, sessions)
    closes = {i: bar.close for i, bar in bars.items()}
    out["total_turnover"] = totals[-1]
    instruments = _instruments(db, ids)
    flows: dict[str, list[GroupFlow]] = {board: [] for board in BOARDS}
    for group_id, group in sorted(groups.items()):
        flows[group["board"]].append(
            group_flow(
                group_id,
                group["board"],
                group["name"],
                sorted(group["members"]),
                closes,
                turnover,
                totals,
                index_closes,
            )
        )
    for board in BOARDS:
        out["boards"][board] = _board(
            db,
            board,
            flows[board],
            {gid: g for gid, g in groups.items() if g["board"] == board},
            sessions,
            turnover,
            closes,
            instruments,
            lists,
        )
    return out


def _briefing(
    db: Session, kind: str, day: date, as_of: datetime | None
) -> dict[str, Any] | None:
    """KIND's state on DAY (#1603 ``app.ai_list.briefing``); None when unreadable."""

    from app.ai_list import briefing

    try:
        return briefing(db, kind, day, None, as_of)
    except Exception:  # the preview shows the rest without it: 「狀態無資料」
        db.rollback()
        return None


def _list_dict(context: ListContext) -> dict[str, Any]:
    return {
        "kind": context.kind,
        "label": KIND_LABELS[context.kind],
        "status": context.status,
        "reason": context.reason,
        "reading_id": context.reading_id,
        "list_date": context.list_date.isoformat() if context.list_date else None,
        "prompt_version": context.prompt_version,
        "picks": len(context.picks),
        "pool_versions": list(context.pool_versions),
        "pool_run_ids": list(context.pool_run_ids),
        "pool_read": context.pool is not None,
        "pool_note": context.pool_note,
    }


def _board(
    db: Session,
    board: str,
    flows: list[GroupFlow],
    groups: Mapping[str, Mapping[str, Any]],
    sessions: Sequence[date],
    turnover: Mapping[int, Sequence[float | None]],
    closes: Mapping[int, Sequence[float | None]],
    instruments: Mapping[int, Any],
    lists: Mapping[str, ListContext],
) -> dict[str, Any]:
    by_id = {flow.group_id: flow for flow in flows}
    ranks = _ranks(db, board, sessions[-1])
    prior = _ranks(db, board, sessions[0])
    hot_ids = sorted(
        (gid for gid in ranks if gid in by_id), key=lambda gid: (ranks[gid], gid)
    )[:TOP_GROUPS]
    hot = []
    for gid in hot_ids:
        members = groups[gid]["members"]
        reps = sorted(
            (i for i in members if (turnover.get(i) or [None])[-1] is not None),
            key=lambda i: (-(turnover[i][-1] or 0.0), i),
        )[:REPRESENTATIVES]
        stocks = []
        for i in reps:
            instrument = instruments.get(i)
            exchange = instrument.exchange if instrument else ""
            symbol = instrument.symbol if instrument else str(i)
            statuses = {
                kind: status_of(lists[kind], i, exchange, symbol) for kind in KINDS
            }
            stocks.append(
                {
                    "instrument_id": i,
                    "exchange": exchange,
                    "symbol": symbol,
                    "name": instrument.name if instrument else "",
                    "turnover": turnover[i][-1],
                    "return_1d": _ret(closes.get(i, []), 1),
                    "status": {
                        kind: {
                            "code": status.code,
                            "label": status.label,
                            "detail": status.detail,
                        }
                        for kind, status in statuses.items()
                    },
                }
            )
        hot.append(
            {
                **_flow_dict(by_id[gid]),
                "rank": ranks[gid],
                "prior_rank": prior.get(gid),
                "representatives": stocks,
            }
        )
    measured = [flow for flow in flows if flow.share_change is not None]
    measured = [flow for flow in measured if flow.with_return >= MIN_MEMBERS]
    inflow = sorted(measured, key=lambda f: (-(f.share_change or 0), f.group_id))
    outflow = sorted(measured, key=lambda f: ((f.share_change or 0), f.group_id))
    return {
        "board": board,
        "label": BOARD_LABELS[board],
        "rank_source": RANK_SOURCES[board],
        "rank_date": sessions[-1].isoformat() if ranks else None,
        "prior_rank_date": sessions[0].isoformat() if prior else None,
        "groups": len(flows),
        "hot": hot,
        "empty_reason": None if ranks else f"no_{RANK_SOURCES[board]}",
        "inflow": [_flow_dict(f) for f in inflow[:MOVERS] if (f.share_change or 0) > 0],
        "outflow": [
            _flow_dict(f) for f in outflow[:MOVERS] if (f.share_change or 0) < 0
        ],
    }
