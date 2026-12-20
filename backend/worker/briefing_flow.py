"""早報資訊區「盤前資金流向」的計算（``briefing_flow_v1``，Issue #1605）。

Read only: it reads what the daily and the 08:15 AI lists stored and writes nothing.
The group figures (share, 占比變化, relative strength, breadth, trend, the reads of
groups, turnover and ranks) are ``app.group_flow``'s, shared with the workbench's
``GET /api/workbench/flow`` (#1709); this module adds the hot groups, the
representatives' list statuses and the section around them.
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
from typing import Any, Mapping, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

# The group figures are app.group_flow's (#1709: the workbench reads the same ones);
# the names the text, the notify preview and the tests read from here stay here.
from app.group_flow import (  # noqa: F401
    BOARD_LABELS,
    BOARDS,
    COOLING,
    INDUSTRY,
    MIN_MEMBERS,
    MIXED,
    NO_DATA,
    PRIOR_SESSIONS,
    RANK_SOURCES,
    THEME,
    TREND_LABELS,
    WARMING,
    GroupFlow,
    group_flow,
    group_rows,
    instruments,
    ranks,
    representatives,
    ret,
    taiex_sessions,
    trend,
    turnover_by_session,
)

VERSION = "briefing_flow_v1"
SPEC = "docs/spec/briefing_flow.md"
TOP_GROUPS = 5
REPRESENTATIVES = 3
MOVERS = 3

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


# The lists' 「狀態」 (今日新單、今日無推薦、補跑、今日失敗、今日未產出) is #1603's
# ``app.ai_list.briefing`` of D, as the 08:45 message's state line reads it.


# --- the pure parts --------------------------------------------------------------------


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
        "return_5d": flow.return_n,
        "rs_1d": flow.rs_1d,
        "rs_5d": flow.rs_n,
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
    groups = group_rows(db, t)
    turnover, totals = turnover_by_session(db, sessions)
    ids = set().union(*(g["members"] for g in groups.values())) if groups else set()
    bars = load_bars(db, ids, sessions)
    closes = {i: bar.close for i, bar in bars.items()}
    out["total_turnover"] = totals[-1]
    names = instruments(db, ids)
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
            names,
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
    names: Mapping[int, Any],
    lists: Mapping[str, ListContext],
) -> dict[str, Any]:
    by_id = {flow.group_id: flow for flow in flows}
    today = ranks(db, board, sessions[-1])
    prior = ranks(db, board, sessions[0])
    hot_ids = sorted(
        (gid for gid in today if gid in by_id), key=lambda gid: (today[gid], gid)
    )[:TOP_GROUPS]
    hot = []
    for gid in hot_ids:
        members = groups[gid]["members"]
        reps = representatives(members, turnover, REPRESENTATIVES)
        stocks = []
        for i in reps:
            instrument = names.get(i)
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
                    "return_1d": ret(closes.get(i, []), 1),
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
                "rank": today[gid],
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
        "rank_date": sessions[-1].isoformat() if today else None,
        "prior_rank_date": sessions[0].isoformat() if prior else None,
        "groups": len(flows),
        "hot": hot,
        "empty_reason": None if today else f"no_{RANK_SOURCES[board]}",
        "inflow": [_flow_dict(f) for f in inflow[:MOVERS] if (f.share_change or 0) > 0],
        "outflow": [
            _flow_dict(f) for f in outflow[:MOVERS] if (f.share_change or 0) < 0
        ],
    }
