"""當晚的族群榜與題材榜名次，存一份之後不再改的（Issue #1848,
docs/ops/SCHEDULING.md 當晚名次的存檔）.

``group_rank_snapshots`` keeps one row per trading day and board: every group's rank,
score (題材榜: heat), 20-session excess, member counts and members as they were before
the next session opened.  The score tables are overwritten by a recompute; this row is not.

``ranking_cutoff`` is the one rule for "that evening's": before it a row may be
replaced by a later computation, from it on nothing changes it.  The writer (``store``)
checks it by ``app.clock.utcnow`` and the table's triggers
(``app.models.RANK_SNAPSHOT_GUARDS``) by the database host's clock.
tools/research/group_hit_rate.py (#1833) imports the rule from here.

``backfill_plan`` finds the days before this table whose stored ranking is shown to be
the one known before the cutoff; every other day is listed with the reason and left out.
"""

from __future__ import annotations

import os
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from datetime import time as clock
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app import trading_calendar
from app.group_flow import BOARDS, GROUP_TYPES, INDUSTRY, THEME
from app.models import (
    Event,
    GroupDailyScore,
    GroupMembership,
    GroupRankSnapshot,
    IngestionRun,
    Instrument,
    ScheduleRun,
    ScheduleRunStep,
    ThemeGroup,
    ThemeHeatRun,
    ThemeHeatScore,
    WorkbenchFlow,
)
from app.theme_heat import THEME_HEAT_VERSION, index_sessions

OPEN_UTC = clock(1, 0)  # 09:00 in Taipei; the database's times are UTC-naive
TOP = 5  # the groups a backfill listing names

# ``basis``: how the row is known to be from before the cutoff.
DAILY = "daily"  # written before it (the daily's step or ``rank-snapshot --date``)
FROM_FLOW = "workbench_flows"  # the evening's stored flow, by its computed_at
FROM_HEAT = "theme_heat_runs"  # the heat run, by its computed_at
FROM_EVENTS = "event_ids"  # the score rows, by the largest event id they read

STORED, UPDATED, UNCHANGED = "stored", "updated", "unchanged"
WRITTEN = (STORED, UPDATED)
PAST_CUTOFF, NO_ROWS, NO_RANKS = "past_cutoff", "no_rows", "no_ranks"

# Why a backfill leaves a day out (besides NO_RANKS).
FILL, EXISTS, STILL_OPEN = "fill", "exists", "still_open"
RECOMPUTED, UNKNOWN, GAP_RUNS = "recomputed", "unknown", "gap_runs"

# The runs that recompute group scores or come before a recompute, as
# tools/research/group_hit_rate.py's.  ``corporate-actions rebuild`` writes no run of
# its own, so a day without one is not proven untouched.
RESCORE_RUN_TYPES = (
    "backtest",
    "industry_repair",
    "instrument_repair",
    "corporate_action_sync",
    "corporate_action_reprice",
    "capital_reduction_factors",
)


def ranking_cutoff(day: date, next_session: date | None) -> datetime:
    """The next session's 09:00 Taipei open, UTC-naive: a ranking of ``day``
    computed before it is that evening's, at or after it is not.  Without a
    known next session the next calendar day, never later than the real open."""

    return datetime.combine(next_session or day + timedelta(days=1), OPEN_UTC)


def cutoff_of(db: Session, day: date) -> datetime:
    """``ranking_cutoff`` by the official holiday schedule.  A closure it does not
    list (a typhoon) only makes the cutoff earlier than the real open."""

    return ranking_cutoff(day, trading_calendar.next_session(db, day).date)


@dataclass(frozen=True)
class Ranking:
    """One board of one day, read from a table that a recompute overwrites."""

    source_version: str
    groups: list[dict[str, Any]]
    source_computed_at: datetime | None

    @property
    def ranked(self) -> int:
        return sum(1 for group in self.groups if group["rank"] is not None)


def _group(
    group_id: str,
    rank: int | None,
    score: float | None,
    excess_20d: float | None,
    members: int | None,
    eligible: int | None,
) -> dict[str, Any]:
    return {
        "group_id": group_id,
        "rank": rank,
        "score": score,
        "excess_20d": excess_20d,
        "member_count": members,
        "eligible_members": eligible,
        # Filled by ``store`` alone: a backfill cannot show who they were.
        "members": None,
    }


def _ordered(groups: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """By rank, ties and the unranked by group id."""

    return sorted(
        groups, key=lambda g: (g["rank"] is None, g["rank"] or 0, g["group_id"])
    )


def members_on(db: Session, day: date, board: str) -> dict[str, list[int]]:
    """{group: its members' instrument ids on ``day``} (role ``member``, stock / ipo),
    as tools/research/group_hit_rate.py reads them."""

    rows = db.execute(
        select(GroupMembership.group_id, GroupMembership.instrument_id)
        .join(ThemeGroup, ThemeGroup.id == GroupMembership.group_id)
        .join(Instrument, Instrument.id == GroupMembership.instrument_id)
        .where(
            ThemeGroup.group_type == GROUP_TYPES[board],
            GroupMembership.role == "member",
            GroupMembership.valid_from <= day,
            or_(GroupMembership.valid_to.is_(None), GroupMembership.valid_to >= day),
            Instrument.instrument_type.in_(("stock", "ipo")),
        )
    )
    out: dict[str, set[int]] = {}
    for group_id, instrument_id in rows:
        out.setdefault(group_id, set()).add(instrument_id)
    return {group_id: sorted(ids) for group_id, ids in out.items()}


def _analyze_times(db: Session, day: date) -> list[datetime]:
    """When each successful daily analyze of ``day`` finished."""

    return list(
        db.scalars(
            select(ScheduleRunStep.finished_at)
            .join(ScheduleRun, ScheduleRun.id == ScheduleRunStep.schedule_run_id)
            .where(
                ScheduleRun.job == "daily",
                ScheduleRun.target_date == day,
                ScheduleRunStep.step == "analyze",
                ScheduleRunStep.status == "success",
                ScheduleRunStep.finished_at.is_not(None),
            )
            .order_by(ScheduleRunStep.finished_at)
        )
    )


def _industry_rows(db: Session, day: date) -> tuple[Ranking | None, int | None]:
    """The day's score rows and the largest event id they read."""

    rows = db.execute(
        select(
            GroupDailyScore.group_id,
            GroupDailyScore.rank,
            GroupDailyScore.score,
            GroupDailyScore.relative_return_20d,
            GroupDailyScore.eligible_members,
            GroupDailyScore.details_json,
        )
        .join(ThemeGroup, ThemeGroup.id == GroupDailyScore.group_id)
        .where(
            GroupDailyScore.trading_date == day,
            ThemeGroup.group_type == GROUP_TYPES[INDUSTRY],
        )
    ).all()
    if not rows:
        return None, None
    groups, versions, through = [], set(), []
    for group_id, rank, score, excess, eligible, details in rows:
        details = details or {}
        groups.append(
            _group(group_id, rank, score, excess, details.get("member_count"), eligible)
        )
        versions.add(str(details.get("hot_group_version") or "unmarked"))
        event_id = (details.get("catalyst_inputs") or {}).get("events_through_id")
        if event_id is not None:
            through.append(int(event_id))
    # The score rows have no time of their own: the daily's latest analyze of the day.
    times = _analyze_times(db, day)
    ranking = Ranking(
        "hot_group_v1 " + "+".join(sorted(versions)),
        _ordered(groups),
        times[-1] if times else None,
    )
    return ranking, max(through, default=None)


def _theme_rows(db: Session, day: date) -> Ranking | None:
    run = db.scalar(
        select(ThemeHeatRun).where(
            ThemeHeatRun.trading_date == day,
            ThemeHeatRun.version == THEME_HEAT_VERSION,
        )
    )
    if run is None:
        return None
    groups = [
        _group(
            row.group_id,
            row.rank,
            row.heat,
            ((row.components_json or {}).get("excess_20d") or {}).get("raw"),
            row.member_count,
            row.eligible_members,
        )
        for row in db.scalars(
            select(ThemeHeatScore).where(ThemeHeatScore.run_id == run.id)
        )
    ]
    return Ranking(run.version, _ordered(groups), run.computed_at)


def current_ranking(db: Session, day: date, board: str) -> Ranking | None:
    """The board's ranking of ``day`` as stored now; None without any."""

    if board == INDUSTRY:
        return _industry_rows(db, day)[0]
    return _theme_rows(db, day)


def snapshot_of(db: Session, day: date, board: str) -> GroupRankSnapshot | None:
    return db.scalar(
        select(GroupRankSnapshot).where(
            GroupRankSnapshot.trading_date == day, GroupRankSnapshot.board == board
        )
    )


def _new_row(
    day: date, board: str, ranking: Ranking, basis: str, freeze: datetime, now: datetime
) -> GroupRankSnapshot:
    return GroupRankSnapshot(
        trading_date=day,
        board=board,
        source_version=ranking.source_version,
        groups_json=ranking.groups,
        basis=basis,
        source_computed_at=ranking.source_computed_at,
        freeze_at=freeze,
        captured_at=now,
        code_head=_code_head(),
    )


def _code_head() -> str | None:
    return (os.environ.get("STOCK_GIT_HEAD") or "").strip()[:64] or None


def store(db: Session, day: date, board: str, now: datetime) -> dict[str, Any]:
    """Keep the board's ranking of ``day`` as it is now, unless its cutoff has passed.

    Before the cutoff a changed ranking replaces the row's content and the same one
    leaves the row alone; from the cutoff on nothing is written.  Does not commit."""

    row = snapshot_of(db, day, board)
    freeze = cutoff_of(db, day)
    if row is not None:
        # The holiday schedule may have changed since: only ever earlier.
        freeze = min(freeze, row.freeze_at)
    out: dict[str, Any] = {"freeze_at": freeze.isoformat()}
    if now >= freeze:
        return {"status": PAST_CUTOFF, **out}
    ranking = current_ranking(db, day, board)
    if ranking is None:
        return {"status": NO_ROWS, **out}
    if not ranking.ranked:
        return {"status": NO_RANKS, **out}
    members = members_on(db, day, board)
    for group in ranking.groups:
        group["members"] = members.get(group["group_id"], [])
    out |= {"groups": len(ranking.groups), "ranked": ranking.ranked}
    # [the ranking's count, the members kept]: the two are counted apart, and a
    # membership may have changed since the ranking was computed.
    differ = {
        group["group_id"]: [group["member_count"], len(group["members"])]
        for group in ranking.groups
        if group["member_count"] != len(group["members"])
    }
    if differ:
        out["member_count_differs"] = differ
    if row is None:
        db.add(_new_row(day, board, ranking, DAILY, freeze, now))
        db.flush()
        return {"status": STORED, **out}
    if (row.source_version, row.groups_json) == (
        ranking.source_version,
        ranking.groups,
    ):
        return {"status": UNCHANGED, **out}
    row.source_version = ranking.source_version
    row.groups_json = ranking.groups
    row.basis = DAILY
    row.source_computed_at = ranking.source_computed_at
    row.freeze_at = freeze
    row.captured_at = now
    row.code_head = _code_head()
    db.flush()
    return {"status": UPDATED, **out}


def missing_days(db: Session, until: date) -> dict[str, dict[str, Any]]:
    """Per board, the TAIEX sessions after its first snapshot and up to ``until``
    that have none: how many, and the latest."""

    sessions = [day for day, _close in index_sessions(db, until)]
    out = {}
    for board in BOARDS:
        have = set(
            db.scalars(
                select(GroupRankSnapshot.trading_date).where(
                    GroupRankSnapshot.board == board
                )
            )
        )
        first = min(have, default=None)
        gaps = [d for d in sessions if first and d > first and d not in have]
        out[board] = {
            "count": len(gaps),
            "latest": gaps[-1].isoformat() if gaps else None,
        }
    return out


# --- the backfill -----------------------------------------------------------------------


def _flow_ranking(db: Session, day: date, limit: datetime) -> Ranking | None:
    """The industry board of the latest ``workbench_flows`` row of ``day`` (any
    version) computed before ``limit``; one without ranks is none."""

    row = db.scalar(
        select(WorkbenchFlow)
        .where(WorkbenchFlow.trading_date == day, WorkbenchFlow.computed_at < limit)
        .order_by(WorkbenchFlow.computed_at.desc(), WorkbenchFlow.id.desc())
        .limit(1)
    )
    if row is None:
        return None
    board = (row.payload_json.get("boards") or {}).get(INDUSTRY) or {}
    groups = [
        # The flow has no score and no eligible count.
        _group(g["group_id"], g["rank"], None, g.get("rs_20d"), g.get("members"), None)
        for g in board.get("groups") or []
    ]
    ranking = Ranking(row.version, _ordered(groups), row.computed_at)
    return ranking if ranking.ranked else None


def _score_evidence(
    db: Session, day: date, limit: datetime, through: int | None
) -> tuple[str, dict[str, list[str]]]:
    """(FILL, RECOMPUTED, UNKNOWN or GAP_RUNS, what was seen): were the day's score
    rows computed before ``limit``?

    The rule of tools/research/group_hit_rate.py's ``score_days``: the largest event
    id they read is below the first event dated after the day (a collect keeps no
    event dated after its target, and a re-read event keeps its id), a daily analyze
    succeeded before the limit and none was at work from it on.  One that failed or
    was killed counts too: the scores are committed before the signals.

    What that cannot see is a recompute after the limit and before those events came
    in: a day is left out when a run of ``RESCORE_RUN_TYPES`` was at work then.  A
    backtest run again keeps its row's ``started_at``, and its old ``finished_at``
    while it runs."""

    later = db.execute(
        select(Event.id, Event.collected_at).where(Event.event_date > day)
    ).all()
    first_id = min((i for i, _at in later), default=None)
    by_events = None if through is None else first_id is None or through < first_id
    again = sorted(
        db.scalars(
            select(ScheduleRunStep.status)
            .join(ScheduleRun, ScheduleRun.id == ScheduleRunStep.schedule_run_id)
            .where(
                ScheduleRun.job == "daily",
                ScheduleRun.target_date == day,
                ScheduleRunStep.step == "analyze",
                ScheduleRunStep.status != "skipped",
                or_(
                    ScheduleRunStep.finished_at.is_(None),
                    ScheduleRunStep.finished_at >= limit,
                ),
            )
        )
    )
    until = min((at for _i, at in later if at is not None), default=datetime.max)
    runs = sorted(
        db.scalars(
            select(IngestionRun.run_type).where(
                IngestionRun.run_type.in_(RESCORE_RUN_TYPES),
                IngestionRun.started_at < until,
                or_(
                    IngestionRun.finished_at.is_(None),
                    IngestionRun.finished_at >= limit,
                    IngestionRun.status == "running",
                ),
            )
        )
    )
    seen = {}
    if again:
        seen["later_analyze"] = again
    if runs:
        seen["gap_runs"] = runs
    if by_events is False or again:
        return RECOMPUTED, seen
    if not by_events or not any(at < limit for at in _analyze_times(db, day)):
        return UNKNOWN, seen
    return (GAP_RUNS if runs else FILL), seen


def _industry_candidate(
    db: Session, day: date, limit: datetime
) -> tuple[str, str | None, Ranking | None, dict[str, Any]]:
    rows, through = _industry_rows(db, day)
    flow = _flow_ranking(db, day, limit)
    status, seen = (
        (NO_ROWS, {}) if rows is None else _score_evidence(db, day, limit, through)
    )
    extra: dict[str, Any] = dict(seen)
    if flow is not None:
        if status == FILL and rows is not None:
            stored = {g["group_id"]: g["rank"] for g in rows.groups}
            evening = {g["group_id"]: g["rank"] for g in flow.groups}
            extra["rank_mismatches"] = sum(
                stored.get(key) != evening.get(key) for key in stored | evening
            )
        return FILL, FROM_FLOW, flow, extra
    if status == FILL and rows is not None:
        # The analyze that finished before the limit (none did after it).
        return FILL, FROM_EVENTS, rows, extra
    return status, None, None, extra


def _theme_candidate(
    db: Session, day: date, limit: datetime
) -> tuple[str, str | None, Ranking | None, dict[str, Any]]:
    ranking = _theme_rows(db, day)
    if ranking is None:
        return NO_ROWS, None, None, {}
    if ranking.source_computed_at is None or ranking.source_computed_at >= limit:
        return RECOMPUTED, None, None, {}
    return FILL, FROM_HEAT, ranking, {}


@dataclass(frozen=True)
class Planned:
    day: date
    board: str
    status: str  # FILL, or why not
    freeze_at: datetime
    basis: str | None
    ranking: Ranking | None
    extra: dict[str, Any]

    def listing(self) -> dict[str, Any]:
        """What to check before ``--apply``: a row written wrong cannot be changed."""

        out: dict[str, Any] = {
            "date": self.day.isoformat(),
            "board": self.board,
            "status": self.status,
            **self.extra,
        }
        if self.status == FILL and self.ranking is not None:
            at = self.ranking.source_computed_at
            out |= {
                "basis": self.basis,
                "source_computed_at": at.isoformat() if at else None,
                "freeze_at": self.freeze_at.isoformat(),
                "ranked": self.ranking.ranked,
                "top": [g["group_id"] for g in self.ranking.groups[:TOP]],
            }
        return out


def _source_days(db: Session, board: str) -> list[date]:
    """Every day with a ranking of the board in some table."""

    if board == THEME:
        query = select(ThemeHeatRun.trading_date).where(
            ThemeHeatRun.version == THEME_HEAT_VERSION
        )
        return sorted(set(db.scalars(query)))
    scores = (
        select(GroupDailyScore.trading_date)
        .join(ThemeGroup, ThemeGroup.id == GroupDailyScore.group_id)
        .where(ThemeGroup.group_type == GROUP_TYPES[INDUSTRY])
        .distinct()
    )
    return sorted(
        set(db.scalars(scores)) | set(db.scalars(select(WorkbenchFlow.trading_date)))
    )


def backfill_plan(db: Session, now: datetime) -> list[Planned]:
    """Every day of both boards: filled with its evidence, or why it is not.  A day
    before its cutoff is the daily's (or ``rank-snapshot --date``'s) to write."""

    plan = []
    for board in BOARDS:
        candidate = _industry_candidate if board == INDUSTRY else _theme_candidate
        for day in _source_days(db, board):
            limit = cutoff_of(db, day)
            basis, ranking, extra = None, None, {}
            if snapshot_of(db, day, board) is not None:
                status = EXISTS
            elif now < limit:
                status = STILL_OPEN
            else:
                status, basis, ranking, extra = candidate(db, day, limit)
                if status == FILL and not (ranking and ranking.ranked):
                    status = NO_RANKS
            plan.append(Planned(day, board, status, limit, basis, ranking, extra))
    return plan


def apply_backfill(db: Session, plan: Iterable[Planned], now: datetime) -> int:
    """Write the plan's FILL days; does not commit."""

    count = 0
    for item in plan:
        if item.status == FILL and item.ranking is not None and item.basis:
            db.add(
                _new_row(
                    item.day, item.board, item.ranking, item.basis, item.freeze_at, now
                )
            )
            count += 1
    db.flush()
    return count
