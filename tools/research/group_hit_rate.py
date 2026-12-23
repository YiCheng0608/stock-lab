"""Were the groups we called hot stronger afterwards, and why were the day's
winners missed (#1833).

docs/spec/group_hit_rate.md is the definition (#1833 決定 8003165996, frozen
before any return was computed).  A report, read only (``mode=ro`` +
``query_only``) on a ``tools/ops/copy_db.py`` copy, refused as
``same_pool_compare.refusals``.

Two boards, never mixed: the official industries of ``hot_group_v1`` and the
themes of ``theme_heat_v1``.  Only a ranking shown to be the one known before
the next session's 09:00 open counts.  The evening's own copy
(``group_rank_snapshots``, #1848) is read where there is one, with the members
it kept (``snapshot_days``).  Without one (``score_days``, ``theme_days``): the
score rows are overwritten in place by a recompute, so a row proves its time
by the largest event id it read (``events_through_id``), else the evening's
``workbench_flows`` snapshot is used, else the day is counted and left out.

A hit is a top-5 group whose equal-weight return, D+1 open to the K-th close
(``perf_panel.window_returns``), is above the median of its board; beside it
the expectation of a random draw (a formula) and the top 5 by the stored
20-session excess.  The misses are ``perf_panel.column``'s of the pushed list,
with the consecutive list dates a stock was missed.  Nothing is judged; fewer
than ``MIN_INDEPENDENT`` independent samples is 樣本不足.
"""

from __future__ import annotations

import argparse
import bisect
import csv
import json
import statistics
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backtest_baseline as bb  # noqa: E402
import evidence_lib as lib  # noqa: E402
import perf_panel as pp  # noqa: E402
import portfolio_research as pr  # noqa: E402
import same_pool_compare as sp  # noqa: E402

from app.indicators import is_synthetic_bar  # noqa: E402
from app.rank_snapshot import RESCORE_RUN_TYPES, ranking_cutoff  # noqa: E402

VERSION = 2  # 2: reads group_rank_snapshots (#1848)
DESIGN = "1833"
TOOL = "group_hit_rate"
DECISION = (
    "https://github.com/YiCheng0608/stock-lab/issues/1833#issuecomment-8003165996"
)

INDUSTRY, THEME = "industry", "theme"
BOARDS = {
    INDUSTRY: {
        "name": "產業榜",
        "source": "hot_group_v1",
        "group_type": "official_industry",
    },
    THEME: {"name": "題材榜", "source": "theme_heat_v1", "group_type": "theme"},
}
THEME_VERSION = "theme_heat_v1"
TOP = 5  # the workbench's and the briefing's 熱門族群
HOLDS = (5, 10, 20)
MIN_MEMBERS = pp.MIN_GROUP_MEMBERS
MIN_INDEPENDENT = 10
MILESTONES = (60, 120)
MISS_GROUP = "ai"  # 真實推送
INSUFFICIENT = "樣本不足"
SNAPSHOTS = "group_rank_snapshots"

# Was the stored ranking the one known before the next session's open?
SAVED, RECOMPUTED, UNKNOWN = "saved", "recomputed", "unknown"
STATUS_TEXT = {
    SAVED: "當天存下的",
    RECOMPUTED: "事後重算",
    UNKNOWN: "無法判定",
}

DEFINITIONS = {
    "version": VERSION,
    "boards": BOARDS,
    "top": TOP,
    "holds": list(HOLDS),
    "window": "D+1 open to the K-th close, adjusted, before costs",
    "min_members": MIN_MEMBERS,
    "hit": "equal-weight return above the median of the board's groups with "
    "min_members returns (a tie is not a hit)",
    "random": "share of those groups above the median (formula, no draw)",
    "simple": "the same groups by the stored 20-session excess",
    "independent": "matured list dates // K",
    "min_independent": MIN_INDEPENDENT,
    "saved": "known before the next session's 09:00 Taipei open",
    "misses": "perf_panel.column of the pushed list",
}


# --- the stored rankings ----------------------------------------------------------------


@dataclass
class Group:
    rank: int | None
    momentum: float | None  # the stored 20-session excess
    members: int | None = None  # as the row counted them


@dataclass
class BoardDay:
    board: str
    day: date
    status: str
    source: str | None = None
    groups: dict[str, Group] = field(default_factory=dict)
    # runs in the hole the event id cannot see (see ``score_days``)
    gap_runs: list[str] = field(default_factory=list)
    # rank differs between the score rows and the evening's snapshot
    rank_mismatches: int | None = None
    # the members of that evening, where its copy kept them (#1848)
    members: dict[str, set[int]] | None = None


def _day(value: Any) -> date:
    return date.fromisoformat(str(value)[:10])


def _time(value: Any) -> datetime | None:
    return None if value is None else datetime.fromisoformat(str(value))


def cutoffs(days: Iterable[date], sessions: Sequence[date]) -> dict[date, datetime]:
    """{D: ``ranking_cutoff``} by the copy's sessions."""

    after = dict(zip(sessions, sessions[1:]))
    return {day: ranking_cutoff(day, after.get(day)) for day in days}


def top_groups(groups: Mapping[str, Group]) -> list[str]:
    """The board's first ``TOP`` by the stored rank, ties by group id."""

    ranked = sorted((g.rank, key) for key, g in groups.items() if g.rank is not None)
    return [key for _rank, key in ranked[:TOP]]


def simple_groups(groups: Mapping[str, Group]) -> list[str]:
    """The first ``TOP`` ranked groups by the stored 20-session excess."""

    ranked = sorted(
        (-g.momentum, key)
        for key, g in groups.items()
        if g.rank is not None and g.momentum is not None
    )
    return [key for _value, key in ranked[:TOP]]


def analyze_times(con, tables: set[str]) -> dict[date, list[datetime]]:
    """{target date: when each successful daily analyze of it finished}."""

    if not {"schedule_runs", "schedule_run_steps"} <= tables:
        return {}
    out: dict[date, list[datetime]] = {}
    for target, finished in con.execute(
        "select r.target_date, s.finished_at from schedule_run_steps s "
        "join schedule_runs r on r.id = s.schedule_run_id "
        "where r.job = 'daily' and s.step = 'analyze' and s.status = 'success' "
        "and s.finished_at is not null"
    ):
        out.setdefault(_day(target), []).append(_time(finished))
    return out


def later_analyzes(con, tables: set[str], limits: Mapping[date, datetime]) -> set[date]:
    """The dates with a daily analyze at work from their cutoff on, whatever came
    of it: the scores are committed before the signals, so a failed or killed one
    may have replaced them (``app.rank_snapshot``'s rule)."""

    if not {"schedule_runs", "schedule_run_steps"} <= tables:
        return set()
    out = set()
    for target, finished in con.execute(
        "select r.target_date, s.finished_at from schedule_run_steps s "
        "join schedule_runs r on r.id = s.schedule_run_id "
        "where r.job = 'daily' and s.step = 'analyze' and s.status <> 'skipped'"
    ):
        day, at = _day(target), _time(finished)
        if day in limits and (at is None or at >= limits[day]):
            out.add(day)
    return out


def snapshot_days(con, board: str, end: date | None = None) -> dict[date, BoardDay]:
    """The board's ``group_rank_snapshots``: nothing changes them after the cutoff,
    so no evidence is asked.  ``source`` names the row's ``basis``; a backfilled row
    has no members."""

    if "group_rank_snapshots" not in bb._tables(con):
        return {}
    out = {}
    for day, basis, text in con.execute(
        "select trading_date, basis, groups_json from group_rank_snapshots "
        "where board = ?",
        (board,),
    ):
        day = _day(day)
        if end is not None and day > end:
            continue
        rows = json.loads(text)
        members = {
            row["group_id"]: set(row["members"])
            for row in rows
            if row.get("members") is not None
        }
        out[day] = BoardDay(
            board,
            day,
            SAVED,
            f"{SNAPSHOTS}/{basis}",
            {
                row["group_id"]: Group(
                    row["rank"], row["excess_20d"], row["member_count"]
                )
                for row in rows
            },
            members=members or None,
        )
    return out


def with_snapshots(
    days: Sequence[BoardDay], kept: Mapping[date, BoardDay]
) -> list[BoardDay]:
    """The evening's copy in place of what the tables say now."""

    others = [item for item in days if item.day not in kept]
    return sorted([*kept.values(), *others], key=lambda item: item.day)


def flow_snapshots(
    con, tables: set[str], limits: Mapping[date, datetime]
) -> dict[date, dict[str, Group]]:
    """The industry board of the evening's ``workbench_flows`` (any version),
    the latest computed before D's cutoff; a snapshot without ranks is none."""

    if "workbench_flows" not in tables:
        return {}
    best: dict[date, tuple[datetime, int]] = {}
    for row_id, day, computed in con.execute(
        "select id, trading_date, computed_at from workbench_flows"
    ):
        day, at = _day(day), _time(computed)
        if day not in limits or at >= limits[day]:
            continue
        if day not in best or at > best[day][0]:
            best[day] = (at, row_id)
    out = {}
    for day, (_at, row_id) in best.items():
        payload = json.loads(
            con.execute(
                "select payload_json from workbench_flows where id = ?", (row_id,)
            ).fetchone()[0]
        )
        board = (payload.get("boards") or {}).get(INDUSTRY) or {}
        groups = {
            row["group_id"]: Group(row["rank"], row.get("rs_20d"), row.get("members"))
            for row in board.get("groups") or []
        }
        if any(g.rank is not None for g in groups.values()):
            out[day] = groups
    return out


def score_days(con, sessions: Sequence[date], end: date | None = None):
    """The industry board of every date with ``group_daily_scores`` rows.

    1. The rows are D's own when the largest event id they read is below the
       first event dated after D, a daily analyze of D succeeded before the
       cutoff and none was at work from it on (``later_analyzes``).  A collect
       keeps no event dated after its target day, so those events came in after
       D's evening.  Their date and not ``collected_at`` picks them: a re-read event (the TPEx suspension
       history, every day) keeps its id and gets a new ``collected_at``.
    2. Else the evening's snapshot (``flow_snapshots``).
    3. Else the day is out: ``RECOMPUTED`` when the ids or a later analyze
       show it, ``UNKNOWN`` without evidence.

    What 1 cannot see is a recompute after the open and before the first of
    those events came in: the runs of ``RESCORE_RUN_TYPES`` in that hole are
    listed (a re-read can only make the hole look longer)."""

    tables = bb._tables(con)
    rows: dict[date, dict[str, Group]] = {}
    seen: dict[date, int] = {}
    for day, group, rank, momentum, details in con.execute(
        "select s.trading_date, s.group_id, s.rank, s.relative_return_20d, "
        "sl_json(s.details_json) from group_daily_scores s "
        "join theme_groups g on g.id = s.group_id where g.group_type = ? "
        "order by s.trading_date, s.group_id",
        (BOARDS[INDUSTRY]["group_type"],),
    ):
        day = _day(day)
        if end is not None and day > end:
            continue
        info = json.loads(details or "{}") or {}
        rows.setdefault(day, {})[group] = Group(
            rank, momentum, info.get("member_count")
        )
        through = (info.get("catalyst_inputs") or {}).get("events_through_id")
        if through is not None:
            seen[day] = max(seen.get(day, 0), int(through))
    limits = cutoffs(rows, sessions)
    events = [
        (_day(dated), i, _time(at))
        for i, dated, at in con.execute(
            "select id, event_date, collected_at from events"
        )
    ]
    runs = [
        # still running: an old row run again keeps its old finished_at
        (_time(at), None if status == "running" else _time(ended), kind)
        for kind, status, at, ended in con.execute(
            "select run_type, status, started_at, finished_at from ingestion_runs "
            "where run_type in "
            f"({','.join('?' * len(RESCORE_RUN_TYPES))})",
            RESCORE_RUN_TYPES,
        )
    ]
    analyzed = analyze_times(con, tables)
    later_ones = later_analyzes(con, tables, limits)
    flows = flow_snapshots(con, tables, limits)
    out = []
    for day in sorted(rows):
        limit = limits[day]
        later = [(i, at) for dated, i, at in events if dated > day]
        first_id = min((i for i, _at in later), default=None)
        through = seen.get(day)
        by_events = None if through is None else first_id is None or through < first_id
        times = analyzed.get(day, [])
        again = day in later_ones
        item = BoardDay(INDUSTRY, day, UNKNOWN)
        if by_events and not again and any(at < limit for at in times):
            item.status, item.source = SAVED, "group_daily_scores"
            item.groups = rows[day]
            until = min(
                (at for _i, at in later if at is not None), default=datetime.max
            )
            item.gap_runs = sorted(
                kind
                for at, ended, kind in runs
                if at is not None and at < until and (ended is None or ended >= limit)
            )
            if day in flows:
                stored = flows[day]
                item.rank_mismatches = sum(
                    1
                    for key in set(stored) | set(rows[day])
                    if getattr(stored.get(key), "rank", None)
                    != getattr(rows[day].get(key), "rank", None)
                )
        elif day in flows:
            item.status, item.source = SAVED, "workbench_flows"
            item.groups = flows[day]
        elif by_events is False or again:
            item.status = RECOMPUTED
        out.append(item)
    return with_snapshots(out, snapshot_days(con, INDUSTRY, end))


def theme_days(con, sessions: Sequence[date], end: date | None = None):
    """The theme board of every ``theme_heat_v1`` run: D's own when computed
    before the cutoff."""

    if not {"theme_heat_runs", "theme_heat_scores"} <= bb._tables(con):
        return with_snapshots([], snapshot_days(con, THEME, end))
    runs = [
        (_day(day), row_id, _time(computed))
        for row_id, day, computed in con.execute(
            "select id, trading_date, computed_at from theme_heat_runs "
            "where version = ? order by trading_date",
            (THEME_VERSION,),
        )
    ]
    limits = cutoffs([day for day, _id, _at in runs], sessions)
    out = []
    for day, row_id, computed in runs:
        if end is not None and day > end:
            continue
        if computed >= limits[day]:
            out.append(BoardDay(THEME, day, RECOMPUTED))
            continue
        groups = {}
        for key, rank, members, parts in con.execute(
            "select group_id, rank, member_count, components_json "
            "from theme_heat_scores where run_id = ? order by group_id",
            (row_id,),
        ):
            excess = (json.loads(parts or "{}") or {}).get("excess_20d") or {}
            groups[key] = Group(rank, excess.get("raw"), members)
        out.append(BoardDay(THEME, day, SAVED, "theme_heat_scores", groups))
    return with_snapshots(out, snapshot_days(con, THEME, end))


def board_memberships(con, board: str) -> list[tuple[int, str, str, str | None]]:
    """(instrument, group, valid_from, valid_to) of the board's stock members,
    read on a day by ``perf_panel.groups_on``."""

    return [
        (int(iid), str(group), str(start)[:10], None if end is None else str(end)[:10])
        for iid, group, start, end in con.execute(
            "select m.instrument_id, m.group_id, m.valid_from, m.valid_to "
            "from group_memberships m join theme_groups g on g.id = m.group_id "
            "join instruments i on i.id = m.instrument_id "
            "where g.group_type = ? and m.role = 'member' "
            "and i.instrument_type in ('stock', 'ipo')",
            (BOARDS[board]["group_type"],),
        )
    ]


def members_on(members, day: date) -> dict[str, set[int]]:
    out: dict[str, set[int]] = {}
    for iid, groups in pp.groups_on(members, day).items():
        for group in groups:
            out.setdefault(group, set()).add(iid)
    return out


def day_members(item: BoardDay, members) -> dict[str, set[int]]:
    """The members kept that evening, else today's memberships valid on the day."""

    return item.members if item.members is not None else members_on(members, item.day)


# --- one list date --------------------------------------------------------------------


def evaluate(
    item: BoardDay,
    members: Mapping[str, set[int]],
    returns: Mapping[int, float],
    index_return: float | None,
) -> dict[str, Any] | None:
    """One saved list date and K; None without a group to compare with."""

    by_group = {}
    for key in item.groups:
        values = [returns[iid] for iid in members.get(key, ()) if iid in returns]
        if len(values) >= MIN_MEMBERS:
            by_group[key] = statistics.fmean(values)
    top, simple = top_groups(item.groups), simple_groups(item.groups)
    kept = [key for key in top if key in by_group]
    if not kept:
        return None
    median = statistics.median(by_group.values())

    def rate(keys: Sequence[str]) -> float | None:
        found = [key for key in keys if key in by_group]
        if not found:
            return None
        return sum(1 for key in found if by_group[key] > median) / len(found)

    mean = statistics.fmean(by_group[key] for key in kept)
    beat = None
    if index_return is not None:
        beat = sum(1 for key in kept if by_group[key] > index_return) / len(kept)
    return {
        "top": top,
        "simple": simple,
        "groups": len(by_group),
        "top_dropped": len(top) - len(kept),
        "hit_rate": rate(top),
        "random_rate": sum(1 for v in by_group.values() if v > median) / len(by_group),
        "simple_rate": rate(simple),
        "overlap": len(set(top) & set(simple)),
        "top_return": mean,
        "median_return": median,
        "vs_median": mean - median,
        "index_return": index_return,
        "vs_index": None if index_return is None else mean - index_return,
        "beat_index": beat,
    }


def _mean(rows: Sequence[Mapping[str, Any]], key: str) -> float | None:
    values = [row[key] for row in rows if row[key] is not None]
    return statistics.fmean(values) if values else None


def _difference(rows: Sequence[Mapping[str, Any]], key: str) -> float | None:
    """The hit rate less ``key``, on the days with both."""

    values = [
        row["hit_rate"] - row[key]
        for row in rows
        if row["hit_rate"] is not None and row[key] is not None
    ]
    return statistics.fmean(values) if values else None


def summarize(rows: Sequence[Mapping[str, Any]], hold: int) -> dict[str, Any]:
    """A board's matured list dates of one K, each day the same weight."""

    independent = len(rows) // hold
    return {
        "matured": len(rows),
        "independent": independent,
        "status": INSUFFICIENT if independent < MIN_INDEPENDENT else "listed",
        "milestone": max((m for m in MILESTONES if len(rows) >= m), default=None),
        "hit_rate": _mean(rows, "hit_rate"),
        "random_rate": _mean(rows, "random_rate"),
        "simple_rate": _mean(rows, "simple_rate"),
        "vs_random": _difference(rows, "random_rate"),
        "vs_simple": _difference(rows, "simple_rate"),
        "overlap": _mean(rows, "overlap"),
        "vs_median": _mean(rows, "vs_median"),
        "vs_index": _mean(rows, "vs_index"),
        "beat_index": _mean(rows, "beat_index"),
        "index_missing": sum(1 for row in rows if row["index_return"] is None),
        "top_dropped": sum(row["top_dropped"] for row in rows),
    }


# --- when there will be enough ----------------------------------------------------------


def closed_days(con) -> set[date]:
    if "trading_calendar_days" not in bb._tables(con):
        return set()
    return {
        _day(day)
        for (day,) in con.execute(
            "select calendar_date from trading_calendar_days where kind = 'closed'"
        )
    }


def ready_date(
    positions: Sequence[int],
    cut: int,
    last: int,
    last_day: date,
    hold: int,
    closed: set[date],
) -> date:
    """About when the independent samples reach ``MIN_INDEPENDENT``, if every
    session after ``cut`` is a usable list date.  ``positions`` are the usable
    list dates' session indexes, read up to ``cut`` (``--end``, else the
    copy's last session ``last``); a year whose holidays are not published yet
    counts its weekdays."""

    positions = [*positions, *range(cut + 1, last + 1)]
    need, ahead = MIN_INDEPENDENT * hold, 0
    while True:
        at = last + ahead
        have = sum(1 for p in positions if p + hold <= at) + max(0, ahead - hold)
        if have >= need:
            break
        ahead += 1
    day = last_day
    while ahead:
        day += timedelta(days=1)
        if day.weekday() < 5 and day not in closed:
            ahead -= 1
    return day


# --- the misses ---------------------------------------------------------------------------


def add_streaks(rows: Sequence[dict[str, Any]], dates: Sequence[date]) -> None:
    """``streak``: how many matured list dates in a row, up to this one, the
    stock was in the window's best and not bought (backwards only)."""

    position = {day.isoformat(): k for k, day in enumerate(dates)}
    last: dict[tuple[str, str], tuple[int, int]] = {}
    for row in sorted(rows, key=lambda r: position[r["list_date"]]):
        key, at = (row["exchange"], row["symbol"]), position[row["list_date"]]
        before, count = last.get(key, (-2, 0))
        count = count + 1 if before == at - 1 else 1
        last[key] = (at, count)
        row["streak"] = count


def reason_shares(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    counts = Counter(row["reason"] for row in rows)
    total = sum(counts.values())
    return {
        "total": total,
        "reasons": {name: counts.get(name, 0) for name in pp.MISS_REASONS},
        "shares": {
            name: counts.get(name, 0) / total if total else None
            for name in pp.MISS_REASONS
        },
    }


def misses_of(
    market, quote, ended, days, kind: str, hold: int, end: int, regimes_at, cache
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    """(summary, rows, one row a list date) of the pushed list and one K, by
    ``perf_panel.column``: its reasons, their order, its rows."""

    rows: list[dict[str, Any]] = []
    column = pp.column(
        market, quote, ended, days, MISS_GROUP, hold, end, regimes_at, kind, [],
        cache, [], rows,
    )  # fmt: skip
    position = {day: k for k, day in enumerate(market.panel.sessions)}
    first = column["first_decided_list_date"]
    dates = [
        item.day
        for item in days
        if first is not None
        and item.day.isoformat() >= first
        and item.day in position
        and position[item.day] + hold <= end
    ]
    if not column.get("matured"):
        dates = []
    add_streaks(rows, dates)
    names = {(e, s): name for e, s, name in market.panel.symbols.values()}
    for row in rows:
        row["name"] = names.get((row["exchange"], row["symbol"]), "")
    by_day: dict[str, list[dict[str, Any]]] = {day.isoformat(): [] for day in dates}
    for row in rows:
        by_day[row["list_date"]].append(row)
    day_rows = [
        {"kind": kind, "hold": hold, "list_date": day, **reason_shares(found)}
        for day, found in by_day.items()
    ]
    months: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        months.setdefault(row["list_date"][:7], []).append(row)
    longest: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        key = (row["exchange"], row["symbol"])
        if key not in longest or row["streak"] > longest[key]["streak"]:
            longest[key] = row
    ranked = sorted(longest.values(), key=lambda r: (-r["streak"], r["symbol"]))
    summary = {
        "matured": len(dates),
        "independent": len(dates) // hold,
        "stocks": len(longest),
        **reason_shares(rows),
        "months": {month: reason_shares(found) for month, found in months.items()},
        "longest": [
            {
                **{k: row[k] for k in ("exchange", "symbol", "name", "streak")},
                "last_list_date": row["list_date"],
                "reason": row["reason"],
            }
            for row in ranked[:10]
            if row["streak"] > 1
        ],
    }
    return summary, rows, day_rows


# --- the run ---------------------------------------------------------------------------------


def index_opens(con) -> dict[date, float]:
    """TAIEX's published opens: a close-only row's open is its close."""

    return {
        _day(day): float(value)
        for day, value, source, reason in con.execute(
            "select mb.trading_date, mb.open, mb.source, mb.turnover_reason "
            "from market_bars mb "
            "join instruments i on i.id = mb.instrument_id "
            "where i.instrument_type = 'index' and i.symbol = 'TAIEX' "
            "and mb.open > 0"
        )
        if not is_synthetic_bar(source, reason)
    }


def run(
    db: Path,
    out: Path,
    end_day: date | None = None,
    command: str = "",
    progress: Callable[[str], None] = lambda text: None,
) -> dict[str, Any]:
    started = time.monotonic()
    out.mkdir(parents=True, exist_ok=True)
    con = lib.connect_read_only(db)
    try:
        first_pool = con.execute(
            "select min(trading_date) from candidate_pool_runs where phase = 'evening'"
        ).fetchone()[0]
    finally:
        con.close()
    # perf_panel's own start: the same panel, so the same misses
    start = sp.RESERVE_FIRST
    if first_pool is not None:
        start = min(start, _day(first_pool))
    market = pr.load_market(
        db,
        start - timedelta(days=sp.LOAD_DAYS),
        out / "raw",
        capital_reduction=sp.CAPITAL_REDUCTION,
    )
    panel = market.panel
    sessions = list(panel.sessions)
    end = len(sessions) - 1
    position = {day: k for k, day in enumerate(sessions)}
    progress(f"panel: {time.monotonic() - started:.1f}s")
    cache: dict[tuple, Any] = {}

    def returns_of(day: date, hold: int) -> Mapping[int, float]:
        # perf_panel.coverage_and_misses' key and universe: computed once
        key = ("returns", day, hold)
        if key not in cache:
            at = position[day]
            universe = panel.listed.get(sessions[at + 1]) or list(panel.series)
            cache[key] = pp.window_returns(market.quote, universe, at + 1, at + hold)
        return cache[key]

    con = lib.connect_read_only(db)
    try:
        opens = index_opens(con)
        closed = closed_days(con)
        board_days = {
            INDUSTRY: score_days(con, sessions, end_day),
            THEME: theme_days(con, sessions, end_day),
        }
        members = {board: board_memberships(con, board) for board in BOARDS}
        statuses = dict(con.execute("select id, status from instruments"))
        taiex_days = [day for day in sessions if day in panel.index_close]
        lists = {
            kind: [
                item
                for item in sp.list_days(con, kind, taiex_days, sessions[-1])[0]
                if end_day is None or item.day <= end_day
            ]
            for kind in pp.KINDS
        }
    finally:
        con.close()
    cut = end if end_day is None else bisect.bisect_right(sessions, end_day) - 1
    boards_out: dict[str, Any] = {}
    group_rows: list[dict[str, Any]] = []
    for board, days in board_days.items():
        usable = [d for d in days if d.status == SAVED and d.day in position]
        counted: dict[str, Any] = {
            "name": BOARDS[board]["name"],
            "source": BOARDS[board]["source"],
            "stored_days": len(days),
            "status": {s: sum(1 for d in days if d.status == s) for s in STATUS_TEXT},
            "by_source": dict(Counter(d.source for d in usable)),
            "first_list_date": usable[0].day.isoformat() if usable else None,
            "last_list_date": usable[-1].day.isoformat() if usable else None,
            "gap_run_days": {
                d.day.isoformat(): d.gap_runs for d in usable if d.gap_runs
            },
            "rank_mismatch_days": {
                d.day.isoformat(): d.rank_mismatches
                for d in usable
                if d.rank_mismatches
            },
            "ranks_compared_days": sum(
                1 for d in usable if d.rank_mismatches is not None
            ),
            "holds": {},
        }
        mismatched = {}
        for item in usable:
            found = day_members(item, members[board])
            differ = sorted(
                key
                for key, g in item.groups.items()
                if g.members is not None and g.members != len(found.get(key, ()))
            )
            if differ:
                mismatched[item.day.isoformat()] = differ
        counted["member_mismatch_days"] = mismatched
        for hold in HOLDS:
            rows = []
            no_group = 0
            for item in usable:
                at = position[item.day]
                if at + hold > end:
                    continue
                buy, sell = sessions[at + 1], sessions[at + hold]
                index_return = None
                if buy in opens and panel.index_close.get(sell):
                    index_return = panel.index_close[sell] / opens[buy] - 1.0
                row = evaluate(
                    item,
                    day_members(item, members[board]),
                    returns_of(item.day, hold),
                    index_return,
                )
                if row is None:
                    no_group += 1
                    continue
                rows.append(row)
                group_rows.append(
                    {
                        "board": board,
                        "hold": hold,
                        "list_date": item.day.isoformat(),
                        "ranking_source": item.source,
                        "buy_date": buy.isoformat(),
                        "sell_date": sell.isoformat(),
                        **row,
                        "top": " ".join(row["top"]),
                        "simple": " ".join(row["simple"]),
                    }
                )
            part = summarize(rows, hold)
            spots = [position[d.day] for d in usable]
            part["no_group"] = no_group
            part["immature"] = sum(1 for p in spots if p + hold > end)
            part["ready_about"] = ready_date(
                spots, cut, end, sessions[-1], hold, closed
            ).isoformat()
            counted["holds"][str(hold)] = part
        boards_out[board] = counted
    progress(f"boards: {time.monotonic() - started:.1f}s")
    ended = bb.last_bars(panel, statuses)
    quote = bb.exit_quote(market, ended)
    regimes_at = bb.regimes_by_day(panel)
    miss_rows: list[dict[str, Any]] = []
    miss_days: list[dict[str, Any]] = []
    misses_out: dict[str, Any] = {}
    for kind, spec in pp.KINDS.items():
        entry = {"name": pp.KIND_NAMES[kind], "main": spec.main, "holds": {}}
        for hold in spec.holds:
            summary, rows, by_day = misses_of(
                market, quote, ended, lists[kind], kind, hold, end, regimes_at, cache
            )
            entry["holds"][str(hold)] = summary
            miss_rows += rows
            miss_days += by_day
        misses_out[kind] = entry
        progress(f"misses {kind}: {time.monotonic() - started:.1f}s")
    result: dict[str, Any] = {
        "version": VERSION,
        "design": DESIGN,
        "tool": TOOL,
        "decision": DECISION,
        "command": command,
        "copy": pr.copy_facts(db),
        "end": None if end_day is None else end_day.isoformat(),
        "definitions": DEFINITIONS,
        "boards": boards_out,
        "misses": misses_out,
    }
    result["conclusion"] = conclusion(boards_out)
    result["brief"] = brief(result)
    result["elapsed_seconds"] = round(time.monotonic() - started, 1)
    peak = lib._load("backtest_research").peak_memory_gb()
    result["peak_memory_gb"] = None if peak is None else round(peak, 2)
    write_outputs(out, result, group_rows, miss_rows, miss_days)
    return result


# --- output ------------------------------------------------------------------------------------

GROUP_FIELDS = [
    "board", "hold", "list_date", "ranking_source", "buy_date", "sell_date",
    "groups", "top", "simple", "overlap", "top_dropped", "hit_rate",
    "random_rate", "simple_rate", "top_return", "median_return", "vs_median",
    "index_return", "vs_index", "beat_index",
]  # fmt: skip
MISS_FIELDS = [*pp.MISS_FIELDS, "name", "streak"]
MISS_DAY_FIELDS = [
    "kind", "hold", "list_date", "total", *pp.MISS_REASONS,
    *(f"{name}_share" for name in pp.MISS_REASONS),
]  # fmt: skip


def _pct(value: float | None, digits: int = 1) -> str:
    return "—" if value is None else f"{value * 100:.{digits}f}%"


def _points(value: float | None, digits: int = 1) -> str:
    return "—" if value is None else f"{value * 100:+.{digits}f}"


def _num(value: float | None, digits: int = 1) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def _reasons(part: Mapping[str, Any]) -> str:
    if not part["total"]:
        return "—"
    found = sorted(part["reasons"].items(), key=lambda pair: (-pair[1], pair[0]))
    return "、".join(
        f"`{name}` {count}（{_pct(part['shares'][name], 0)}）"
        for name, count in found
        if count
    )


def conclusion(boards: Mapping[str, Any]) -> str:
    """The report's first line: can anything be concluded."""

    parts = [
        (entry["name"], hold, part)
        for entry in boards.values()
        for hold, part in entry["holds"].items()
    ]
    enough = [f"{name} {hold} 日" for name, hold, p in parts if p["status"] == "listed"]
    if not enough:
        return f"不能下結論：每一格都是「{INSUFFICIENT}」（獨立樣本不到 {MIN_INDEPENDENT}）。"
    return (
        f"獨立樣本滿 {MIN_INDEPENDENT} 的只有 {'、'.join(enough)}；其他格都是"
        f"「{INSUFFICIENT}」，不能下結論。數字只列出，不判定。"
    )


def brief(result: Mapping[str, Any]) -> list[str]:
    """What the monthly review copies: the conclusion, the boards, the misses."""

    lines = [f"**{result['conclusion']}**", ""]
    ready = []
    for entry in result["boards"].values():
        waiting = [
            f"{hold} 日約 {part['ready_about']}"
            for hold, part in entry["holds"].items()
            if part["status"] == INSUFFICIENT
        ]
        if waiting:
            ready.append(f"{entry['name']} " + "、".join(waiting))
    if ready:
        lines += [
            f"照每個交易日多一個可用名單日估，獨立樣本滿 {MIN_INDEPENDENT} 的時間："
            + "；".join(ready)
            + "。還沒公布休市日的年份只扣週末，會再晚幾天。",
            "",
        ]
    lines += [
        "| 榜 | 持有 | 成熟名單日／獨立 | 前 5 名命中率 | 隨機期望 | 只看 20 日漲幅 "
        "| 減隨機 | 減 20 日漲幅 | 前 5 減中位數 | 對加權指數 | 判讀 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for entry in result["boards"].values():
        for hold, part in entry["holds"].items():
            note = INSUFFICIENT if part["status"] == INSUFFICIENT else "只列出"
            if part["milestone"]:
                note += f"；已滿 {part['milestone']} 個成熟名單日"
            lines.append(
                f"| {entry['name']} | {hold} 日 | {part['matured']}／{part['independent']} "
                f"| {_pct(part['hit_rate'])} | {_pct(part['random_rate'])} "
                f"| {_pct(part['simple_rate'])} | {_points(part['vs_random'])} "
                f"| {_points(part['vs_simple'])} | {_points(part['vs_median'], 2)} "
                f"| {_points(part['vs_index'], 2)} | {note} |"
            )
    lines += ["", "差距的單位是百分點；報酬不扣成本。", ""]
    for entry in result["boards"].values():
        status = entry["status"]
        lines.append(
            f"- {entry['name']}（`{entry['source']}`）存了 {entry['stored_days']} 天："
            + "、".join(f"{STATUS_TEXT[key]} {status[key]}" for key in STATUS_TEXT)
            + "；只算當天存下的。"
        )
    lines += [
        "",
        "漏選（真實推送的名單，同窗報酬前 10 名裡沒買到的）：",
        "",
        "| 名單 | K | 成熟名單日／獨立 | 筆數（檔數） | 原因與占比 | 最長連續漏選 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for entry in result["misses"].values():
        for hold, part in entry["holds"].items():
            longest = part["longest"][0] if part["longest"] else None
            streak = (
                f"{longest['symbol']} {longest['name']} {longest['streak']} 個名單日"
                if longest
                else "—"
            )
            lines.append(
                f"| {entry['name']} | {hold}{'（主看）' if int(hold) == entry['main'] else ''} "
                f"| {part['matured']}／{part['independent']} "
                f"| {part['total']}（{part['stocks']}） | {_reasons(part)} | {streak} |"
            )
    lines += [
        "",
        "相鄰名單日的窗大多重疊，連續漏選的天數因此偏高。",
    ]
    return lines


def markdown(result: Mapping[str, Any], miss_days: Sequence[Mapping[str, Any]]) -> str:
    copy = result["copy"]
    lines = [
        "# 熱門族群命中率與漏選追蹤（#1833）",
        "",
        *result["brief"],
        "",
        "## 資料與口徑",
        "",
        f"- 副本：最新交易日 {copy.get('latest')}，alembic `{copy.get('alembic')}`"
        + (f"；名單日到 {result['end']}" if result["end"] else ""),
        f"- 口徑：`docs/spec/group_hit_rate.md`；決定 {result['decision']}",
        "",
        "## 排名是不是當天存下的",
        "",
    ]
    for entry in result["boards"].values():
        lines += [
            f"### {entry['name']}",
            "",
            f"- 可用名單日：{entry['first_list_date'] or '—'}～{entry['last_list_date'] or '—'}；"
            "來源 "
            + (
                "、".join(f"`{k}` {n} 天" for k, n in entry["by_source"].items())
                or "無"
            ),
            "- 開盤後到下一批事件進來之前，有可能重算族群的 run（分不出來，仍計入）："
            + (
                "；".join(
                    f"{day} {'、'.join(kinds)}"
                    for day, kinds in entry["gap_run_days"].items()
                )
                or "0 天"
            ),
            f"- 和當晚快照比對名次：比了 {entry['ranks_compared_days']} 天，不同的 "
            + (
                "、".join(
                    f"{day}（{n} 個族群）"
                    for day, n in entry["rank_mismatch_days"].items()
                )
                or "0 天"
            ),
            "- 成員數和存下的列不同："
            + (
                "；".join(
                    f"{day} {len(keys)} 個族群"
                    for day, keys in entry["member_mismatch_days"].items()
                )
                or "0 天"
            ),
            "- 前 5 名不足 3 檔有報酬、從分母拿掉的："
            + "、".join(
                f"{h} 日 {p['top_dropped']}" for h, p in entry["holds"].items()
            ),
            "- 前 5 名全都不足 3 檔有報酬、整天不算的名單日："
            + "、".join(f"{h} 日 {p['no_group']}" for h, p in entry["holds"].items()),
            "- 前 5 名和只看 20 日漲幅的前 5 名平均重疊："
            + "、".join(
                f"{h} 日 {_num(p['overlap'])}" for h, p in entry["holds"].items()
            ),
            "- 贏加權指數的族群比例："
            + "、".join(
                f"{h} 日 {_pct(p['beat_index'])}" for h, p in entry["holds"].items()
            )
            + "；指數沒有開盤價的名單日 "
            + "、".join(
                f"{h} 日 {p['index_missing']}" for h, p in entry["holds"].items()
            ),
            "",
        ]
    lines += ["## 漏選", ""]
    for kind, entry in result["misses"].items():
        for hold, part in entry["holds"].items():
            if not part["matured"]:
                continue
            lines += [f"### {entry['name']} K＝{hold}", ""]
            lines += [
                f"- {month}：{found['total']} 筆，{_reasons(found)}"
                for month, found in part["months"].items()
            ]
            if part["longest"]:
                lines.append(
                    "- 連續漏選最久："
                    + "、".join(
                        f"{row['symbol']} {row['name']} {row['streak']}"
                        f"（到 {row['last_list_date']}，`{row['reason']}`）"
                        for row in part["longest"]
                    )
                )
            lines += ["", "| 名單日 | 漏選 | 原因與占比 |", "| --- | --- | --- |"]
            lines += [
                f"| {row['list_date']} | {row['total']} | {_reasons(row)} |"
                for row in miss_days
                if row["kind"] == kind and row["hold"] == int(hold)
            ]
            lines.append("")
    lines += [
        "漏選原因代碼："
        + "；".join(f"`{k}` {v}" for k, v in pp.MISS_REASONS.items())
        + "。",
        "",
        f"耗時 {result.get('elapsed_seconds')} 秒，峰值 {result.get('peak_memory_gb')} GB；"
        f"命令 `{result['command']}`",
        "",
    ]
    return "\n".join(lines)


def write_outputs(out: Path, result, group_rows, miss_rows, miss_days) -> None:
    (out / "tables.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    (out / "summary.md").write_text(markdown(result, miss_days), encoding="utf-8")
    flat = [
        {
            **{key: row[key] for key in ("kind", "hold", "list_date", "total")},
            **row["reasons"],
            **{f"{name}_share": share for name, share in row["shares"].items()},
        }
        for row in miss_days
    ]
    for name, fields, rows in (
        ("group_days.csv", GROUP_FIELDS, group_rows),
        ("misses.csv", MISS_FIELDS, miss_rows),
        ("miss_days.csv", MISS_DAY_FIELDS, flat),
    ):
        with (out / name).open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"{TOOL}.py", description=__doc__)
    parser.add_argument("--db", required=True, help="a copy_db.py production copy")
    parser.add_argument("--out", required=True)
    parser.add_argument(
        "--end",
        type=date.fromisoformat,
        help="the last list date; the returns still read to the copy's last session",
    )
    parser.add_argument("--min-free-gb", type=float, default=bb.MIN_FREE_GB)
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    args = _parser().parse_args(argv)
    db = Path(args.db)
    problems = sp.refusals(db, args.min_free_gb)
    if problems:
        print(json.dumps({"refused": problems}, ensure_ascii=False))
        return 2
    result = run(
        db,
        Path(args.out),
        args.end,
        command=f"python tools/research/{TOOL}.py " + " ".join(argv),
        progress=lambda text: print(text, file=sys.stderr, flush=True),
    )
    print(
        json.dumps(
            {
                "out": str(Path(args.out).resolve()),
                "elapsed_seconds": result["elapsed_seconds"],
                "peak_memory_gb": result["peak_memory_gb"],
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
