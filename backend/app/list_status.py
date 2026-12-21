"""A stock's status in the two AI lists of a session date, and the workbench's two
list-status endpoints (#1605, #1710).

The status (入選、池內未挑、限額、候選池外、風險、價位失效、無資料) is read from the
stored rows only (docs/spec/briefing_flow.md「名單狀態」); whatever is not stored is
無資料 with its reason, never a guess. ``list_context`` / ``status_of`` were the
briefing's (``worker.briefing_flow``, which now reads them from here, its output
unchanged); the workbench reads the same ones (docs/spec/workbench.md「端點」):

- ``hot_stocks`` (``GET /api/workbench/hot-stocks``, shared): both boards' hot groups'
  representatives (``app.group_flow.hot_representatives``, the briefing's) with their
  short and hold statuses, the lists' states of D (#1603 ``app.ai_list.briefing``)
  and the list date. Nothing here reads holdings, plans or the watchlist.
- ``mine`` (``GET /api/workbench/mine``, personal): the user's held stocks, open
  tracking plans and watchlist, each with its sources, T's industry and theme ids
  and the two statuses.

Read only: nothing here writes to the database. The short list reads
``SHORT_POOL_VERSIONS``' pool, the hold list ``CANDIDATE_POOL_VERSIONS``' (a pool
run of the other kind on the same day is never read: short_pool.md「存放與讀取」).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Iterable, Mapping

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.group_flow import NO_DATA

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

    def as_dict(self) -> dict[str, str]:
        return {"code": self.code, "label": self.label, "detail": self.detail}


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


def list_briefing(
    db: Session, kind: str, day: date, as_of: datetime | None
) -> dict[str, Any] | None:
    """KIND's state on DAY (#1603 ``app.ai_list.briefing``); None when unreadable."""

    from app.ai_list import briefing

    try:
        return briefing(db, kind, day, None, as_of)
    except Exception:  # the preview shows the rest without it: 「狀態無資料」
        db.rollback()
        return None


def day_lists(
    db: Session, day: date, as_of: datetime | None = None
) -> tuple[dict[str, ListContext], dict[str, dict[str, Any] | None]]:
    """Both kinds' lists of DAY and their states; a list that is not done takes
    #1603's wording of its reason (「今天名單未產出（呼叫逾時）」)."""

    lists = {kind: list_context(db, day, kind, as_of) for kind in KINDS}
    briefs: dict[str, dict[str, Any] | None] = {}
    for kind, context in lists.items():
        brief = list_briefing(db, kind, day, as_of)
        if brief is not None and context.status != "done":
            context.reason_text = brief.get("reason_text")
        briefs[kind] = brief
    return lists, briefs


# --- the workbench (GET /api/workbench/hot-stocks, /mine) -------------------------------

HOT_VERSION = "workbench_hot_stocks_v1"
MINE_VERSION = "workbench_mine_v1"
SPEC = "docs/spec/workbench.md"
INFERENCE = "推論"
# A day of the lists: one with a champion reading of either kind that ended, done or
# not (a running one has no answer yet).
ENDED = ("done", "failed", "rejected")
NO_LIST_DAY = "no_ai_list_reading"
NO_TAIEX = "no_taiex_session"
HOLDING = "holding"
PLAN = "plan"
WATCHLIST = "watchlist"
SOURCES = (HOLDING, PLAN, WATCHLIST)


def latest_list_day(db: Session) -> date | None:
    """The latest session date with a champion reading (either kind) that ended."""

    from sqlalchemy import func

    from app.models import AiListReading

    return db.scalar(
        select(func.max(AiListReading.session_date)).where(
            AiListReading.role == "champion",
            AiListReading.list_kind.in_(KINDS),
            AiListReading.status.in_(ENDED),
        )
    )


def _data_date(db: Session, day: date) -> date | None:
    """T: the last TAIEX session before DAY."""

    from app.group_flow import taiex_sessions

    sessions = taiex_sessions(db, day, 1)
    return sessions[-1][0] if sessions else None


def _list_head(context: ListContext, brief: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "kind": context.kind,
        "label": KIND_LABELS[context.kind],
        "status": context.status,
        "reason": context.reason,
        "reason_text": context.reason_text,
        "list_date": context.list_date.isoformat() if context.list_date else None,
        "pool_versions": list(context.pool_versions),
        "pool_read": context.pool is not None,
        "pool_note": context.pool_note,
        "briefing": brief,
    }


def _no_day_lists() -> dict[str, ListContext]:
    from app.candidate_pool import CANDIDATE_POOL_VERSIONS
    from app.short_pool import SHORT_POOL_VERSIONS

    return {
        kind: ListContext(
            kind,
            "missing",
            NO_LIST_DAY,
            reason_text="還沒有任何一天的名單判讀",
            pool_versions=SHORT_POOL_VERSIONS
            if kind == SHORT
            else CANDIDATE_POOL_VERSIONS,
        )
        for kind in KINDS
    }


def _head(
    version: str, db: Session, session_date: date | None
) -> tuple[dict[str, Any], dict[str, ListContext], date | None]:
    """The answer's head (D, T, the two lists) and the lists' contexts."""

    day = session_date or latest_list_day(db)
    out: dict[str, Any] = {
        "version": version,
        "spec": SPEC,
        "requested_session_date": session_date.isoformat() if session_date else None,
        "session_date": day.isoformat() if day else None,
        "data_date": None,
        "inference": INFERENCE,
        "lists": {},
        "empty_reason": None,
    }
    if day is None:
        lists = _no_day_lists()
        out["lists"] = {kind: _list_head(c, None) for kind, c in lists.items()}
        out["empty_reason"] = NO_LIST_DAY
        return out, lists, None
    lists, briefs = day_lists(db, day)
    out["lists"] = {kind: _list_head(lists[kind], briefs[kind]) for kind in KINDS}
    t = _data_date(db, day)
    out["data_date"] = t.isoformat() if t else None
    if t is None:
        out["empty_reason"] = NO_TAIEX
    return out, lists, t


def statuses(
    lists: Mapping[str, ListContext], instrument_id: int, exchange: str, symbol: str
) -> dict[str, dict[str, str]]:
    return {
        kind: status_of(lists[kind], instrument_id, exchange, symbol).as_dict()
        for kind in KINDS
    }


def hot_stocks(db: Session, session_date: date | None) -> dict[str, Any]:
    """The hot groups' representatives of D's data date T with their statuses in D's
    two lists (docs/spec/workbench.md「端點」). Shared: no personal field."""

    from app.group_flow import hot_representatives

    out, lists, t = _head(HOT_VERSION, db, session_date)
    out["boards"] = {}
    if t is None:
        return out
    for board, hot in hot_representatives(db, t).items():
        groups = []
        for group in hot["groups"]:
            stocks = [
                {
                    **stock,
                    "status": statuses(
                        lists,
                        stock["instrument_id"],
                        stock["exchange"],
                        stock["symbol"],
                    ),
                }
                for stock in group["representatives"]
            ]
            groups.append({**group, "representatives": stocks})
        out["boards"][board] = {**hot, "groups": groups}
    return out


def _my_instruments(db: Session) -> dict[int, set[str]]:
    """Each of the user's stocks with its sources: held (``shares > 0``), an open
    tracking plan (``pending`` / ``triggered``), the watchlist."""

    from app.domain import PLAN_OPEN_STATUSES
    from app.models import Instrument, PortfolioPosition, TrackingPlan

    mine: dict[int, set[str]] = {}
    reads: Iterable[tuple[str, Any]] = (
        (
            HOLDING,
            select(PortfolioPosition.instrument_id).where(PortfolioPosition.shares > 0),
        ),
        (
            PLAN,
            select(TrackingPlan.instrument_id).where(
                TrackingPlan.status.in_(PLAN_OPEN_STATUSES),
                TrackingPlan.cancelled_at.is_(None),
            ),
        ),
        (WATCHLIST, select(Instrument.id).where(Instrument.is_watchlisted.is_(True))),
    )
    for source, query in reads:
        for instrument_id in db.scalars(query):
            mine.setdefault(instrument_id, set()).add(source)
    return mine


def _group_ids(
    db: Session, ids: Iterable[int], day: date
) -> dict[int, dict[str, list]]:
    """Each stock's active industry and theme groups valid on DAY (role ``member``)."""

    from app.group_flow import BOARDS, GROUP_TYPES
    from app.models import GroupMembership, ThemeGroup

    board_of = {value: key for key, value in GROUP_TYPES.items()}
    out: dict[int, dict[str, list]] = {i: {b: [] for b in BOARDS} for i in ids}
    if not out:
        return out
    rows = db.execute(
        select(GroupMembership.instrument_id, ThemeGroup.group_type, ThemeGroup.id)
        .join(ThemeGroup, ThemeGroup.id == GroupMembership.group_id)
        .where(
            GroupMembership.instrument_id.in_(sorted(out)),
            ThemeGroup.active.is_(True),
            ThemeGroup.group_type.in_(tuple(GROUP_TYPES.values())),
            GroupMembership.role == "member",
            GroupMembership.valid_from <= day,
            (GroupMembership.valid_to.is_(None)) | (GroupMembership.valid_to >= day),
        )
    )
    # Two spans of one membership may both cover DAY (the key has valid_from): once.
    found: dict[int, dict[str, set]] = {i: {b: set() for b in BOARDS} for i in out}
    for instrument_id, group_type, group_id in rows:
        found[instrument_id][board_of[group_type]].add(group_id)
    return {
        i: {board: sorted(groups) for board, groups in boards.items()}
        for i, boards in found.items()
    }


def mine(db: Session, session_date: date | None) -> dict[str, Any]:
    """The user's stocks with their sources, T's groups and D's two statuses
    (docs/spec/workbench.md「端點」). Personal: never kept in the shared cache."""

    from app.group_flow import instruments

    out, lists, t = _head(MINE_VERSION, db, session_date)
    sources = _my_instruments(db)
    names = instruments(db, sources)
    groups = _group_ids(db, sources, t) if t else {}
    order = {source: k for k, source in enumerate(SOURCES)}
    stocks = []
    for instrument_id, found in sources.items():
        instrument = names.get(instrument_id)
        exchange = instrument.exchange if instrument else ""
        symbol = instrument.symbol if instrument else str(instrument_id)
        boards = groups.get(instrument_id)
        stocks.append(
            {
                "instrument_id": instrument_id,
                "exchange": exchange,
                "symbol": symbol,
                "name": instrument.name if instrument else "",
                "sources": sorted(found, key=order.__getitem__),
                "industry_ids": boards["industry"] if boards else None,
                "theme_ids": boards["theme"] if boards else None,
                "status": statuses(lists, instrument_id, exchange, symbol),
            }
        )
    stocks.sort(key=lambda s: (order[s["sources"][0]], s["symbol"], s["exchange"]))
    out["stocks"] = stocks
    return out
