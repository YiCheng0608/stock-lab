"""族群資金流：群組的成交額占比、占比變化、相對強度、廣度與升溫退潮（#1605、#1709）.

The group figures of the briefing's 族群資金流 (``worker.briefing_flow``,
docs/spec/briefing_flow.md) and of the workbench's 5／10／20 日輪動
(``GET /api/workbench/flow``, docs/spec/workbench.md), one calculation for both:
the window N = 5 is the briefing's 占比變化, the same number on the site and in the
message. Read only: nothing here writes to the database. The daily's ``workbench_flow``
step (``worker.workbench_flow``, #1717) stores ``workbench_flow`` of each day in
``workbench_flows``; ``stored_workbench_flow`` reads it back, or computes a day the
table lacks.

- 占比 ``share(d)``: the members' available turnover (``market_bars.turnover`` with
  ``turnover_status=available``) over the day's total of every stock / ipo; None
  when the day has no total or no member has an available turnover. A member without an available turnover adds nothing
  (no 0 was measured) and is counted in ``turnover_missing``.
- 占比變化 ``Δ_N = share(T) − mean(share(T−N … T−1))`` in percentage points; None
  when any of the N days before T has no share.
- 相對強度 ``RS_N``: the members' equal-weight N-session return (on T's price basis,
  ``app.candidate_pool.load_bars``) minus TAIEX's; None below ``MIN_MEMBERS``
  members with an N-session return.
- 升溫／退潮 ``trend(Δ_N, RS_N)``; 廣度 is T's only.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Iterable, Mapping, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.theme_heat import THEME_HEAT_VERSION

PRIOR_SESSIONS = 5  # the briefing's base and its 5-session return
WINDOWS = (5, 10, 20)  # the workbench's 5／10／20 日輪動
RETURN_WINDOWS = (1, 5, 10, 20)
MIN_MEMBERS = 3  # members with a return, for a group's relative strength
INSTRUMENT_TYPES = ("stock", "ipo")
INDUSTRY = "industry"
THEME = "theme"
BOARDS = (INDUSTRY, THEME)
GROUP_TYPES = {INDUSTRY: "official_industry", THEME: "theme"}
BOARD_LABELS = {INDUSTRY: "產業（官方產業別）", THEME: "跨業題材（題材表）"}
RANK_SOURCES = {INDUSTRY: "hot_group_v1", THEME: THEME_HEAT_VERSION}

NO_DATA = "no_data"
WARMING = "warming"
COOLING = "cooling"
MIXED = "mixed"
TREND_LABELS = {WARMING: "升溫", COOLING: "退潮", MIXED: "分歧", NO_DATA: "無資料"}


# --- the pure parts --------------------------------------------------------------------


def mean(values: Iterable[float | None]) -> float | None:
    kept = [value for value in values if value is not None]
    return sum(kept) / len(kept) if kept else None


def ret(closes: Sequence[float | None], back: int) -> float | None:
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
    count of such members is ``turnover_missing``); a day without a total, or with
    no member having an available turnover, is None."""

    ids = list(members)
    out: list[float | None] = []
    for k, total in enumerate(totals):
        if not total:
            out.append(None)
            continue
        values = [turnover.get(i, [None] * len(totals))[k] for i in ids]
        kept = [value for value in values if value is not None]
        # No member with an available turnover: nothing was measured, so no share
        # (a 0 here would read as a group the money left, #1734).
        out.append(sum(kept) / total if kept else None)
    return out


def base_share(day_shares: Sequence[float | None], window: int) -> float | None:
    """The mean share of the WINDOW sessions before the last one; None when there are
    fewer sessions or any of them has no share (a base with a missing day is none)."""

    if len(day_shares) <= window:
        return None
    base = day_shares[-1 - window : -1]
    prior = mean(base)
    if prior is not None and any(value is None for value in base):
        return None
    return prior


def trend(share_change: float | None, rs: float | None) -> str:
    if share_change is None or rs is None:
        return NO_DATA
    if share_change > 0 and rs > 0:
        return WARMING
    if share_change < 0 and rs < 0:
        return COOLING
    return MIXED


def member_return(
    members: Sequence[int], closes: Mapping[int, Sequence[float | None]], back: int
) -> tuple[float | None, int]:
    """The members' equal-weight BACK-session return and how many members have one;
    None below ``MIN_MEMBERS``."""

    returns = [ret(closes.get(i, []), back) for i in members]
    count = sum(1 for value in returns if value is not None)
    return (mean(returns) if count >= MIN_MEMBERS else None), count


@dataclass(frozen=True)
class GroupFlow:
    """One group's figures for a window N (the briefing's is 5): ``share_change`` is
    Δ_N, ``return_n`` / ``rs_n`` the N-session return and relative strength, and
    ``trend`` reads those two."""

    group_id: str
    board: str
    name: str
    members: int
    with_return: int  # members with a 1-session return
    share: float | None
    prior_share: float | None
    share_change: float | None  # percentage points
    return_1d: float | None
    return_n: float | None
    rs_1d: float | None
    rs_n: float | None
    up: int
    down: int
    flat: int
    trend: str
    turnover_missing: int
    window: int = PRIOR_SESSIONS


def group_flow(
    group_id: str,
    board: str,
    name: str,
    members: Sequence[int],
    closes: Mapping[int, Sequence[float | None]],
    turnover: Mapping[int, Sequence[float | None]],
    totals: Sequence[float | None],
    index_closes: Sequence[float | None],
    window: int = PRIOR_SESSIONS,
) -> GroupFlow:
    """One group's figures over the sessions (oldest first, T last) for WINDOW."""

    day_shares = shares(turnover, members, totals)
    share = day_shares[-1] if day_shares else None
    prior = base_share(day_shares, window)
    change = None if share is None or prior is None else (share - prior) * 100
    r1 = {i: ret(closes.get(i, []), 1) for i in members}
    with_return = sum(1 for value in r1.values() if value is not None)
    ret_1d = mean(r1.values()) if with_return >= MIN_MEMBERS else None
    ret_n, _ = member_return(members, closes, window)
    index_1d = ret(index_closes, 1)
    index_n = ret(index_closes, window)
    rs_1d = None if ret_1d is None or index_1d is None else ret_1d - index_1d
    rs_n = None if ret_n is None or index_n is None else ret_n - index_n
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
        return_n=ret_n,
        rs_1d=rs_1d,
        rs_n=rs_n,
        up=sum(1 for value in r1.values() if value is not None and value > 0),
        down=sum(1 for value in r1.values() if value is not None and value < 0),
        flat=sum(1 for value in r1.values() if value == 0),
        trend=trend(change, rs_n),
        turnover_missing=missing,
        window=window,
    )


def rotation(
    members: Sequence[int],
    closes: Mapping[int, Sequence[float | None]],
    turnover: Mapping[int, Sequence[float | None]],
    totals: Sequence[float | None],
    index_closes: Sequence[float | None],
    windows: Sequence[int] = WINDOWS,
) -> dict[str, Any]:
    """The workbench's figures of one group (docs/spec/workbench.md「5／10／20 日輪動」):
    T's share, Δ_N and trend_N for each of WINDOWS, RS for 1 and each window, T's
    breadth. Each window is ``group_flow`` of that window, so N = 5 is the briefing's."""

    flows = {
        n: group_flow("", "", "", members, closes, turnover, totals, index_closes, n)
        for n in windows
    }
    first = flows[windows[0]]
    out: dict[str, Any] = {
        "members": first.members,
        "with_return": first.with_return,
        "share": first.share,
    }
    for n in windows:
        out[f"share_change_pp_{n}"] = flows[n].share_change
    out["rs_1d"] = first.rs_1d
    for n in windows:
        out[f"rs_{n}d"] = flows[n].rs_n
    out["breadth"] = {"up": first.up, "down": first.down, "flat": first.flat}
    for n in windows:
        out[f"trend_{n}"] = flows[n].trend
    out["turnover_missing"] = first.turnover_missing
    return out


# --- the database reads ----------------------------------------------------------------


def taiex_sessions(db: Session, before: date, count: int) -> list[tuple[date, float]]:
    """The last COUNT TAIEX sessions before BEFORE (oldest first), with the close."""

    from app.theme_heat import index_sessions

    rows = [row for row in index_sessions(db, before) if row[0] < before]
    return rows[-count:]


def group_rows(db: Session, day: date) -> dict[str, dict[str, Any]]:
    """Each active industry and theme group with its members valid on DAY (stock /
    ipo, role ``member``): ``board``, ``name`` and the set of ``members``."""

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


def turnover_by_session(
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


def ranks(db: Session, board: str, day: date) -> dict[str, int]:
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


def representatives(
    members: Iterable[int],
    turnover: Mapping[int, Sequence[float | None]],
    count: int,
) -> list[int]:
    """The COUNT members with the largest available turnover on T (the last session)."""

    return sorted(
        (i for i in members if (turnover.get(i) or [None])[-1] is not None),
        key=lambda i: (-(turnover[i][-1] or 0.0), i),
    )[:count]


def instruments(db: Session, ids: Iterable[int]) -> dict[int, Any]:
    from app.models import Instrument

    ids = sorted(set(ids))
    if not ids:
        return {}
    return {
        row.id: row
        for row in db.scalars(select(Instrument).where(Instrument.id.in_(ids)))
    }


# --- the workbench's flow (GET /api/workbench/flow) --------------------------------------

WORKBENCH_VERSION = "workbench_flow_v2"
WORKBENCH_SPEC = "docs/spec/workbench.md"
REPRESENTATIVES = 3
MOVERS = 3


def workbench_flow(db: Session, day: date | None) -> dict[str, Any]:
    """Both boards' groups on T, the last TAIEX session on or before DAY (the latest
    without DAY), with T's share, Δ_5/10/20, RS_1/5/10/20, breadth, trend_5/10/20, the
    stored rank of T and of T−5 and 3 representatives each; inflow / outflow by Δ_5 as
    the briefing's. Shared data only: nothing here reads holdings, plans or the
    watchlist (docs/spec/workbench.md「端點」)."""

    from app.candidate_pool import load_bars
    from app.theme_heat import index_sessions

    last = max(WINDOWS)
    history = index_sessions(db, day or date.max)
    sessions_close = history[-(last + 1) :]
    out: dict[str, Any] = {
        "version": WORKBENCH_VERSION,
        "spec": WORKBENCH_SPEC,
        "requested_date": day.isoformat() if day else None,
        "data_date": None,
        "sessions": [],
        "windows": list(WINDOWS),
        "total_turnover": None,
        "boards": {},
        "empty_reason": None,
    }
    if not sessions_close:
        out["empty_reason"] = "no_taiex_session"
        return out
    sessions = [row[0] for row in sessions_close]
    index_closes = [row[1] for row in sessions_close]
    t = sessions[-1]
    out["data_date"] = t.isoformat()
    out["sessions"] = [s.isoformat() for s in sessions]
    groups = group_rows(db, t)
    turnover, totals = turnover_by_session(db, sessions)
    out["total_turnover"] = totals[-1]
    ids = set().union(*(g["members"] for g in groups.values())) if groups else set()
    bars = load_bars(db, ids, sessions, batch_actions=True)
    closes = {i: bar.close for i, bar in bars.items()}
    prior_day = (
        sessions[-1 - PRIOR_SESSIONS] if len(sessions) > PRIOR_SESSIONS else None
    )
    reps = {
        gid: representatives(g["members"], turnover, REPRESENTATIVES)
        for gid, g in groups.items()
    }
    names = instruments(db, (i for chosen in reps.values() for i in chosen))
    for board in BOARDS:
        today = ranks(db, board, t)
        prior = ranks(db, board, prior_day) if prior_day else {}
        rows = []
        for gid, group in sorted(groups.items()):
            if group["board"] != board:
                continue
            figures = rotation(
                sorted(group["members"]), closes, turnover, totals, index_closes
            )
            rows.append(
                {
                    "group_id": gid,
                    "name": group["name"],
                    "rank": today.get(gid),
                    "prior_rank": prior.get(gid),
                    **figures,
                    "representatives": [
                        _stock(i, names.get(i), turnover, closes) for i in reps[gid]
                    ],
                }
            )
        rows.sort(key=lambda r: (r["rank"] is None, r["rank"] or 0, r["group_id"]))
        out["boards"][board] = _workbench_board(board, rows, t, prior_day, today, prior)
    return out


def _stock(
    instrument_id: int,
    instrument: Any,
    turnover: Mapping[int, Sequence[float | None]],
    closes: Mapping[int, Sequence[float | None]],
) -> dict[str, Any]:
    return {
        "instrument_id": instrument_id,
        "exchange": instrument.exchange if instrument else "",
        "symbol": instrument.symbol if instrument else str(instrument_id),
        "name": instrument.name if instrument else "",
        "turnover": turnover[instrument_id][-1],
        "return_1d": ret(closes.get(instrument_id, []), 1),
    }


def _workbench_board(
    board: str,
    rows: list[dict[str, Any]],
    t: date,
    prior_day: date | None,
    today: Mapping[str, int],
    prior: Mapping[str, int],
) -> dict[str, Any]:
    change = f"share_change_pp_{PRIOR_SESSIONS}"
    measured = [
        r for r in rows if r[change] is not None and r["with_return"] >= MIN_MEMBERS
    ]
    inflow = sorted(measured, key=lambda r: (-r[change], r["group_id"]))
    outflow = sorted(measured, key=lambda r: (r[change], r["group_id"]))

    def mover(row: dict[str, Any]) -> dict[str, Any]:
        return {"group_id": row["group_id"], "name": row["name"], change: row[change]}

    return {
        "board": board,
        "label": BOARD_LABELS[board],
        "rank_source": RANK_SOURCES[board],
        "rank_date": t.isoformat() if today else None,
        "prior_rank_date": prior_day.isoformat() if prior and prior_day else None,
        "empty_reason": None if today else f"no_{RANK_SOURCES[board]}",
        "groups": rows,
        "inflow": [mover(r) for r in inflow[:MOVERS] if r[change] > 0],
        "outflow": [mover(r) for r in outflow[:MOVERS] if r[change] < 0],
    }


# --- the workbench's hot stocks (GET /api/workbench/hot-stocks, #1710) -------------------

TOP_GROUPS = 5  # the briefing's 熱門族群


def hot_representatives(
    db: Session, day: date, top: int = TOP_GROUPS, count: int = REPRESENTATIVES
) -> dict[str, dict[str, Any]]:
    """Each board's first TOP groups by the stored rank of DAY (T) among the groups with
    members valid on T, each with its COUNT members of the largest available turnover
    on T: the briefing's 熱門族群 and 代表股 (``worker.briefing_flow``), read without
    the shares and returns. Shared data only, no list status (``app.list_status``)."""

    groups = group_rows(db, day)
    turnover, _ = turnover_by_session(db, [day])
    reps: dict[str, list[int]] = {}
    out: dict[str, dict[str, Any]] = {}
    for board in BOARDS:
        today = ranks(db, board, day)
        hot = sorted(
            (gid for gid in today if gid in groups and groups[gid]["board"] == board),
            key=lambda gid: (today[gid], gid),
        )[:top]
        for gid in hot:
            reps[gid] = representatives(groups[gid]["members"], turnover, count)
        out[board] = {
            "board": board,
            "label": BOARD_LABELS[board],
            "rank_source": RANK_SOURCES[board],
            "rank_date": day.isoformat() if today else None,
            "empty_reason": None if today else f"no_{RANK_SOURCES[board]}",
            "groups": [
                {"group_id": gid, "name": groups[gid]["name"], "rank": today[gid]}
                for gid in hot
            ],
        }
    names = instruments(db, (i for chosen in reps.values() for i in chosen))
    for hot in out.values():
        for group in hot["groups"]:
            group["representatives"] = [
                {
                    "instrument_id": i,
                    "exchange": names[i].exchange if i in names else "",
                    "symbol": names[i].symbol if i in names else str(i),
                    "name": names[i].name if i in names else "",
                    "turnover": turnover[i][-1],
                }
                for i in reps[group["group_id"]]
            ]
    return out


# --- the stored flow (workbench_flows, #1717) ------------------------------------------

STORED = "stored"
COMPUTED = "computed"


def flow_day(db: Session, day: date | None) -> date | None:
    """T of ``workbench_flow(db, day)``: the last TAIEX session on or before DAY (the
    latest without DAY); None without any."""

    from app.theme_heat import index_sessions

    history = index_sessions(db, day or date.max)
    return history[-1][0] if history else None


def stored_flow(db: Session, t: date) -> dict[str, Any] | None:
    """The stored answer of T under the current ``WORKBENCH_VERSION`` (none: not
    stored, or only under another version)."""

    from app.models import WorkbenchFlow

    return db.scalar(
        select(WorkbenchFlow.payload_json).where(
            WorkbenchFlow.trading_date == t,
            WorkbenchFlow.version == WORKBENCH_VERSION,
        )
    )


def stored_workbench_flow(db: Session, day: date | None) -> dict[str, Any]:
    """``GET /api/workbench/flow``: the stored answer of T with this request's
    ``requested_date`` and ``source=stored``; a day the table lacks is
    ``workbench_flow`` computed now, ``source=computed``, and is not written (a GET
    writes nothing). The two are the same but for ``source`` (docs/spec/workbench.md
    「存表」)."""

    t = flow_day(db, day)
    payload = stored_flow(db, t) if t else None
    if payload is not None:
        out = dict(payload)
        out["requested_date"] = day.isoformat() if day else None
        out["source"] = STORED
        return out
    out = workbench_flow(db, day)
    out["source"] = COMPUTED
    return out
