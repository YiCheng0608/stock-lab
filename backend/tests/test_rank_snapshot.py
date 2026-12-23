"""當晚的族群榜與題材榜名次（group_rank_snapshots，#1848）.

A row may be replaced until the next session's 09:00 in Taipei and never after: not by
analyze, ``theme-heat --since`` or ``workbench-flow --since``, nor by SQL (the table's
triggers).  ``clock`` moves both clocks, the writer's and the database's.
"""

from __future__ import annotations

import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app import rank_snapshot as rs
from app.db import enable_sqlite_foreign_keys
from app.models import (
    ChipSnapshot,
    Event,
    GroupDailyScore,
    GroupMembership,
    GroupRankSnapshot,
    IngestionRun,
    Instrument,
    RawPayload,
    ScheduleRun,
    ScheduleRunStep,
    TechnicalFeature,
    ThemeHeatRun,
    ThemeHeatScore,
    TradingCalendarDay,
    WorkbenchFlow,
)
from test_group_flow import SESSIONS, T, _engine, _seed
from test_perf_panel import _tool
from worker import cli, pipeline, schedule_runs
from worker import rank_snapshot as worker_rs
from worker.theme_heat import run_theme_heat_range
from worker.workbench_flow import run_workbench_flow_range

INDUSTRY, THEME = rs.BOARDS
NEXT = T + timedelta(days=1)  # T is a Monday
hit_rate = _tool("group_hit_rate")
CUTOFF = datetime(NEXT.year, NEXT.month, NEXT.day, 1)
EVENING = datetime(T.year, T.month, T.day, 14)


class Clock:
    """The writer's ``utcnow`` and the triggers' ``datetime('now')``."""

    def __init__(self, engine, monkeypatch):
        self.now = EVENING
        monkeypatch.setattr(worker_rs, "utcnow", lambda: self.now)
        raw = engine.raw_connection()
        raw.driver_connection.create_function(
            "datetime", 1, lambda _value: self.now.strftime("%Y-%m-%d %H:%M:%S")
        )
        raw.close()


def _calendar(db: Session, closed: dict[date, str]) -> None:
    raw = RawPayload(
        source="test", endpoint="e", payload_path="p", sha256="0" * 64,
        collected_at=EVENING,
    )  # fmt: skip
    db.add(raw)
    db.flush()
    for day, name in {date(2026, 1, 1): "元旦", **closed}.items():
        db.add(TradingCalendarDay(
            exchange="TWSE", calendar_date=day, year=day.year, kind="closed",
            name=name, source="test", collected_at=EVENING, raw_payload_id=raw.id,
        ))  # fmt: skip
    db.commit()


@pytest.fixture
def engine(monkeypatch):
    engine = _engine()
    _seed(engine)
    with Session(engine) as db:
        _calendar(db, {})
        # The evening's scores as analyze writes them.
        for row in db.scalars(select(GroupDailyScore)):
            row.score, row.relative_return_20d = 90.0 - row.rank, row.rank / 100
            row.eligible_members = 3
            row.details_json = {
                "hot_group_version": "1.3.0",
                "member_count": 4,
                "catalyst_inputs": {"events_through_id": 5},
            }
        for score in db.scalars(select(ThemeHeatScore)):
            score.member_count = score.eligible_members = 3
            score.components_json = {"excess_20d": {"raw": 0.25, "percentile": 1.0}}
        db.scalar(select(ThemeHeatRun)).computed_at = EVENING - timedelta(minutes=5)
        # What analyze needs to rank a group: features and institutional flows.
        for (stock,) in db.execute(
            select(Instrument.id).where(Instrument.instrument_type == "stock")
        ).all():
            db.add(TechnicalFeature(
                instrument_id=stock, trading_date=T, features_json={}
            ))  # fmt: skip
            for day in SESSIONS:
                db.add(ChipSnapshot(
                    instrument_id=stock, trading_date=day, foreign_buy=stock,
                    trust_buy=0, dealer_buy=0,
                ))  # fmt: skip
        db.commit()
    monkeypatch.setattr(
        pipeline,
        "SessionLocal",
        sessionmaker(bind=engine, autoflush=False, expire_on_commit=False),
    )
    yield engine
    engine.dispose()


@pytest.fixture
def clock(engine, monkeypatch):
    return Clock(engine, monkeypatch)


def rows(engine) -> dict[tuple[date, str], dict]:
    """Every row, every column."""

    names = [column.name for column in GroupRankSnapshot.__table__.columns]
    with Session(engine) as db:
        return {
            (row.trading_date, row.board): {name: getattr(row, name) for name in names}
            for row in db.scalars(select(GroupRankSnapshot))
        }


def statuses(result: dict) -> dict[str, str]:
    return {board: item["status"] for board, item in result["boards"].items()}


def both(status: str) -> dict[str, str]:
    return {INDUSTRY: status, THEME: status}


def add_analyze(db, day: date, when: datetime | None, status="success") -> None:
    run = ScheduleRun(job="daily", target_date=day, status=status, started_at=EVENING)
    db.add(run)
    db.flush()
    db.add(ScheduleRunStep(schedule_run_id=run.id, step="analyze", status=status,
                           finished_at=when))  # fmt: skip


def rerank(engine) -> None:
    """Another ranking of T in place, as a rebuild leaves it."""

    with Session(engine) as db:
        for row in db.scalars(
            select(GroupDailyScore).where(GroupDailyScore.trading_date == T)
        ):
            row.rank = 4 - row.rank
        db.scalar(select(ThemeHeatScore)).heat = 0.1
        db.commit()


# --- the cutoff -------------------------------------------------------------------------


def test_the_cutoff_is_the_next_sessions_open(engine):
    friday, monday = date(2026, 12, 18), date(2026, 12, 21)
    assert rs.ranking_cutoff(friday, monday) == datetime(2026, 12, 21, 1)
    # No next session known: the next calendar day, never later than the real open.
    assert rs.ranking_cutoff(friday, None) == datetime(2026, 12, 19, 1)
    with Session(engine) as db:
        assert rs.cutoff_of(db, T) == CUTOFF
        assert rs.cutoff_of(db, friday) == datetime(2026, 12, 21, 1)  # a weekend
        # 2027's schedule is not published: the year's last session.
        assert rs.cutoff_of(db, date(2026, 12, 31)) == datetime(2027, 1, 1, 1)
        db.add(TradingCalendarDay(
            exchange="TWSE", calendar_date=date(2026, 12, 25), year=2026, kind="closed",
            name="行憲紀念日", source="test", collected_at=EVENING, raw_payload_id=1,
        ))  # fmt: skip
        db.commit()
    with Session(engine) as db:  # a holiday, then the weekend
        assert rs.cutoff_of(db, date(2026, 12, 24)) == datetime(2026, 12, 28, 1)


# --- AC-1 -------------------------------------------------------------------------------


def test_the_evening_is_stored_with_both_boards(engine, clock):
    def members(group_id):
        with Session(engine) as db:
            return sorted(db.scalars(select(GroupMembership.instrument_id).where(
                GroupMembership.group_id == group_id
            )))  # fmt: skip

    with Session(engine) as db:
        add_analyze(db, T, EVENING - timedelta(minutes=20))
        db.commit()
    result = worker_rs.run_rank_snapshot(T)
    assert (result["status"], result["records"]) == ("success", 2)
    assert statuses(result) == both("stored")
    stored = rows(engine)
    industry, theme = stored[(T, INDUSTRY)], stored[(T, THEME)]
    assert [g["group_id"] for g in industry["groups_json"]] == [
        "ind_a", "ind_b", "ind_c",
    ]  # fmt: skip
    assert industry["groups_json"][0] == {
        "group_id": "ind_a", "rank": 1, "score": 89.0, "excess_20d": 0.01,
        "member_count": 4, "eligible_members": 3, "members": members("ind_a"),
    }  # fmt: skip
    assert len(members("ind_a")) == 3
    assert theme["groups_json"] == [
        {
            "group_id": "th_x", "rank": 1, "score": 0.9, "excess_20d": 0.25,
            "member_count": 3, "eligible_members": 3, "members": members("th_x"),
        }
    ]  # fmt: skip
    assert industry["source_version"] == "hot_group_v1 1.3.0"
    assert theme["source_version"] == "theme_heat_v1"
    assert industry["source_computed_at"] == EVENING - timedelta(minutes=20)
    assert theme["source_computed_at"] == EVENING - timedelta(minutes=5)
    for row in (industry, theme):
        assert (row["basis"], row["freeze_at"]) == ("daily", CUTOFF)
        assert row["captured_at"] == EVENING


def recompute_analyze() -> None:
    with pipeline.SessionLocal() as db:
        pipeline._calculate_group_scores(db, T)
        db.commit()


@pytest.mark.parametrize(
    ("board", "recompute"),
    [
        (INDUSTRY, recompute_analyze),
        (THEME, lambda: run_theme_heat_range(T, T)),
        (None, lambda: run_workbench_flow_range(T)),
    ],
    ids=["analyze", "theme-heat --since", "workbench-flow --since"],
)
def test_a_recompute_changes_a_row_before_the_cutoff_and_never_after(
    engine, clock, board, recompute
):
    worker_rs.run_rank_snapshot(T)
    evening = rows(engine)
    recompute()
    assert rows(engine) == evening  # the recompute itself writes nothing here
    with Session(engine) as db:
        now = {b: rs.current_ranking(db, T, b).groups for b in rs.BOARDS}
        for b in rs.BOARDS:
            valid = rs.members_on(db, T, b)
            for group in now[b]:
                group["members"] = valid.get(group["group_id"], [])
    changed = {b for b in rs.BOARDS if now[b] != evening[(T, b)]["groups_json"]}
    assert changed == ({board} if board else set())

    # From 09:00 on: every column of every row stays.
    clock.now = CUTOFF
    late = worker_rs.run_rank_snapshot(T)
    assert (late["status"], late["records"]) == ("no_data", 0)
    assert statuses(late) == both("past_cutoff")
    assert rows(engine) == evening

    # A minute earlier the same run stores what was computed.
    clock.now = CUTOFF - timedelta(minutes=1)
    early = worker_rs.run_rank_snapshot(T)
    assert statuses(early) == {
        b: "updated" if b in changed else "unchanged" for b in rs.BOARDS
    }
    after = rows(engine)
    for b in rs.BOARDS:
        assert after[(T, b)]["groups_json"] == now[b]
        assert after[(T, b)]["captured_at"] == (clock.now if b in changed else EVENING)


def test_the_same_ranking_leaves_the_row_alone(engine, clock):
    worker_rs.run_rank_snapshot(T)
    evening = rows(engine)
    clock.now += timedelta(hours=1)
    again = worker_rs.run_rank_snapshot(T)
    assert (again["status"], again["records"]) == ("success", 0)
    assert statuses(again) == both("unchanged")
    assert rows(engine) == evening


def test_the_members_are_the_days_and_stay_after_the_cutoff(engine, clock):
    """A member added later with an earlier ``valid_from`` cannot be told apart in
    ``group_memberships`` (#1833 回報 8006112687)."""

    def group():
        return rows(engine)[(T, INDUSTRY)]["groups_json"][0]

    with Session(engine) as db:
        added = db.scalar(select(GroupMembership.instrument_id).where(
            GroupMembership.group_id == "ind_b"
        ))  # fmt: skip
        gone = db.scalar(select(GroupMembership).where(
            GroupMembership.group_id == "ind_a"
        ))  # fmt: skip
        gone.valid_to = SESSIONS[-2]  # not on T
        db.commit()
        left = gone.instrument_id
    boards = worker_rs.run_rank_snapshot(T)["boards"]
    # the ranking counted four (the fixture), the memberships of T are two
    assert boards[INDUSTRY]["member_count_differs"]["ind_a"] == [4, 2]
    assert "member_count_differs" not in boards[THEME]
    before = group()["members"]
    assert len(before) == 2 and left not in before and added not in before
    with Session(engine) as db:
        db.add(GroupMembership(group_id="ind_a", instrument_id=added,
                               valid_from=date(2026, 1, 1)))  # fmt: skip
        db.commit()
    clock.now = CUTOFF
    worker_rs.run_rank_snapshot(T)
    assert group()["members"] == before
    clock.now = CUTOFF - timedelta(minutes=1)
    assert statuses(worker_rs.run_rank_snapshot(T))[INDUSTRY] == "updated"
    assert group()["members"] == sorted([*before, added])


@pytest.mark.parametrize("minutes, stored", [(-1, True), (0, False), (1, False)])
def test_a_day_first_stored_around_the_cutoff(engine, clock, minutes, stored):
    clock.now = CUTOFF + timedelta(minutes=minutes)
    assert statuses(worker_rs.run_rank_snapshot(T)) == both(
        "stored" if stored else "past_cutoff"
    )
    assert len(rows(engine)) == (2 if stored else 0)


def test_a_later_holiday_never_moves_a_rows_cutoff_back(engine, clock):
    worker_rs.run_rank_snapshot(T)
    evening = rows(engine)
    with Session(engine) as db:
        db.add(TradingCalendarDay(
            exchange="TWSE", calendar_date=NEXT, year=2026, kind="closed", name="休市",
            source="test", collected_at=EVENING, raw_payload_id=1,
        ))  # fmt: skip
        db.commit()
    rerank(engine)
    clock.now = CUTOFF
    assert statuses(worker_rs.run_rank_snapshot(T)) == both("past_cutoff")
    assert rows(engine) == evening


# --- a board without a ranking, the step ---------------------------------------------------


def test_a_board_without_a_ranking_says_why_and_the_other_is_stored(engine, clock):
    with Session(engine) as db:
        for row in db.scalars(select(GroupDailyScore)):
            db.delete(row)
        db.commit()
    result = worker_rs.run_rank_snapshot(T)
    assert statuses(result) == {INDUSTRY: "no_rows", THEME: "stored"}
    assert (result["status"], result["reason"]) == ("success", "industry:no_rows")
    assert list(rows(engine)) == [(T, THEME)]
    with Session(engine) as db:
        db.scalar(select(ThemeHeatScore)).rank = None
        db.commit()
    result = worker_rs.run_rank_snapshot(T)
    assert statuses(result) == {INDUSTRY: "no_rows", THEME: "no_ranks"}
    assert result["status"] == "no_data"
    assert rows(engine)[(T, THEME)]["groups_json"][0]["rank"] == 1  # the last stored


def test_the_missing_sessions_are_counted(engine, clock):
    assert worker_rs.run_rank_snapshot(T)["missing"] == {
        board: {"count": 0, "latest": None} for board in rs.BOARDS
    }
    with Session(engine) as db:  # the theme board also has the session 4 before T
        first = rows(engine)[(T, THEME)]
        db.add(GroupRankSnapshot(**{
            **first, "id": 99, "trading_date": SESSIONS[-5], "basis": rs.FROM_HEAT,
        }))  # fmt: skip
        db.commit()
    assert worker_rs.run_rank_snapshot(T)["missing"] == {
        INDUSTRY: {"count": 0, "latest": None},
        THEME: {"count": 3, "latest": SESSIONS[-2].isoformat()},
    }


def test_the_step_follows_theme_heat_and_does_not_block():
    steps = schedule_runs.DAILY_STEPS
    assert steps[steps.index("theme_heat") + 1] == "rank_snapshot"
    assert "rank_snapshot" in schedule_runs.NON_BLOCKING_STEPS
    assert schedule_runs.STEP_REQUIRES["rank_snapshot"] == ()


def test_the_daily_step_stores_the_target(engine, clock):
    assert schedule_runs._rank_snapshot_step(T)["records"] == 2
    assert set(rows(engine)) == {(T, INDUSTRY), (T, THEME)}


def test_a_failed_board_warns_and_the_other_is_stored(
    engine, clock, monkeypatch, capsys
):
    def crash(*_args):
        raise RuntimeError("fixture crash")

    monkeypatch.setattr(rs, "_theme_rows", crash)
    result = worker_rs.run_rank_snapshot(T)
    assert (result["status"], result["records"]) == ("failed", 1)
    assert statuses(result) == {INDUSTRY: "stored", THEME: "failed"}
    assert "fixture crash" in result["error"]
    assert "warning: rank_snapshot 2026-12-14 theme failed" in capsys.readouterr().err
    assert list(rows(engine)) == [(T, INDUSTRY)]


# --- the triggers ---------------------------------------------------------------------------

COLUMNS = (
    "id, trading_date, board, source_version, groups_json, basis, freeze_at, "
    "captured_at"
)


def values(row_id, day: date, board: str, basis: str) -> str:
    at = CUTOFF.strftime("%Y-%m-%d %H:%M:%S.%f")
    return f"({row_id}, '{day}', '{board}', 'v', '[]', '{basis}', '{at}', '{at}')"


def refused(engine, statement: str) -> None:
    before = rows(engine)
    with engine.connect() as connection:
        with pytest.raises(IntegrityError, match="group_rank_snapshots row"):
            connection.execute(text(statement.replace(":", r"\:")))
        connection.rollback()
    assert rows(engine) == before


def test_sql_cannot_change_a_frozen_row(engine, clock):
    worker_rs.run_rank_snapshot(T)
    clock.now = CUTOFF
    ids = {board: row["id"] for (_day, board), row in rows(engine).items()}
    other = SESSIONS[0]
    for statement in (
        "UPDATE group_rank_snapshots SET groups_json = '[]'",
        "DELETE FROM group_rank_snapshots",
        # an INSERT OR REPLACE fires no DELETE trigger: by the day and by the id
        f"INSERT OR REPLACE INTO group_rank_snapshots ({COLUMNS}) VALUES "
        + values("NULL", T, INDUSTRY, "event_ids"),
        f"INSERT OR REPLACE INTO group_rank_snapshots ({COLUMNS}) VALUES "
        + values(ids[INDUSTRY], other, INDUSTRY, "event_ids"),
        # late, as if the daily had written it
        f"INSERT INTO group_rank_snapshots ({COLUMNS}) VALUES "
        + values("NULL", T - timedelta(days=3), INDUSTRY, "daily"),
    ):
        refused(engine, statement)


def test_sql_before_the_cutoff_can_only_change_the_content(engine, clock):
    worker_rs.run_rank_snapshot(T)
    for statement in (
        "DELETE FROM group_rank_snapshots",
        "UPDATE group_rank_snapshots SET freeze_at = '2099-01-01 01:00:00.000000'",
        "UPDATE group_rank_snapshots SET trading_date = '2026-12-01'",
        "UPDATE group_rank_snapshots SET board = board || '2'",
        "UPDATE group_rank_snapshots SET id = id + 100",
    ):
        refused(engine, statement)
    with engine.begin() as connection:
        connection.execute(text("UPDATE group_rank_snapshots SET code_head = 'x'"))
    assert {row["code_head"] for row in rows(engine).values()} == {"x"}


# --- the backfill -----------------------------------------------------------------------------


@pytest.fixture
def past(engine, clock):
    """A week later: T's evening has its analyze, its event and the next day's."""

    clock.now = CUTOFF + timedelta(days=7)
    with Session(engine) as db:
        db.add(Event(id=5, event_date=T, event_type="mops", title="e5", source="t",
                     collected_at=EVENING - timedelta(minutes=30)))  # fmt: skip
        db.add(Event(id=6, event_date=NEXT, event_type="mops", title="e6", source="t",
                     collected_at=CUTOFF + timedelta(hours=12)))  # fmt: skip
        add_analyze(db, T, EVENING - timedelta(minutes=20))
        db.commit()
    return engine


def plan_of(engine, clock, board: str, day: date = T) -> dict:
    with Session(engine) as db:
        found = {
            (item.board, item.day): item for item in rs.backfill_plan(db, clock.now)
        }
    return found[(board, day)].listing()


def test_the_backfill_lists_first_and_writes_once(past, clock):
    listed = worker_rs.run_rank_snapshot_backfill()
    assert (listed["applied"], listed["records"], rows(past)) == (False, 0, {})
    assert listed["summary"] == {
        # the other day's row read event 5, which is dated T: a recompute
        INDUSTRY: {"fill:event_ids": 1, "recomputed": 1},
        THEME: {"fill:theme_heat_runs": 1},
    }
    fills = [day for day in listed["days"] if day["status"] == "fill"]
    assert fills[0] == {
        "date": T.isoformat(), "board": INDUSTRY, "status": "fill",
        "basis": "event_ids",
        "source_computed_at": (EVENING - timedelta(minutes=20)).isoformat(),
        "freeze_at": CUTOFF.isoformat(), "ranked": 3,
        "top": ["ind_a", "ind_b", "ind_c"],
    }  # fmt: skip
    applied = worker_rs.run_rank_snapshot_backfill(apply=True)
    assert applied["records"] == 2 and applied["days"] == listed["days"]
    stored = rows(past)
    assert {key: row["basis"] for key, row in stored.items()} == {
        (T, INDUSTRY): "event_ids",
        (T, THEME): "theme_heat_runs",
    }
    assert stored[(T, INDUSTRY)]["freeze_at"] == CUTOFF
    assert stored[(T, INDUSTRY)]["captured_at"] == clock.now
    for row in stored.values():  # who they were then is not known
        assert {group["members"] for group in row["groups_json"]} == {None}
    rerank(past)
    again = worker_rs.run_rank_snapshot_backfill(apply=True)
    assert again["records"] == 0 and again["summary"][THEME] == {"exists": 1}
    assert rows(past) == stored


def _set_through(db, value):
    for row in db.scalars(
        select(GroupDailyScore).where(GroupDailyScore.trading_date == T)
    ):
        row.details_json = {
            **row.details_json,
            "catalyst_inputs": {"events_through_id": value} if value else None,
        }


def _run(db, kind, start, end=None, status="success"):
    db.add(IngestionRun(run_type=kind, source="t", run_date=T, status=status,
                        started_at=start, finished_at=end))  # fmt: skip


MINUTE, HOUR = timedelta(minutes=1), timedelta(hours=1)


@pytest.mark.parametrize(
    ("change", "status"),
    [
        (lambda db: _set_through(db, 6), "recomputed"),
        (lambda db: _set_through(db, None), "unknown"),
        (lambda db: add_analyze(db, T, CUTOFF), "recomputed"),
        (lambda db: add_analyze(db, T, CUTOFF, "failed"), "recomputed"),
        (lambda db: add_analyze(db, T, None, "running"), "recomputed"),
        (lambda db: add_analyze(db, T, CUTOFF, "skipped"), "fill"),
        (lambda db: add_analyze(db, T, CUTOFF - MINUTE, "failed"), "fill"),
        (lambda db: _run(db, "industry_repair", CUTOFF, CUTOFF + HOUR), "gap_runs"),
        (lambda db: _run(db, "backtest", CUTOFF - HOUR, CUTOFF - MINUTE), "fill"),
        (lambda db: _run(db, "backtest", CUTOFF - HOUR, CUTOFF + HOUR), "gap_runs"),
        (lambda db: _run(db, "backtest", CUTOFF - HOUR, None, "failed"), "gap_runs"),
        # the row of an earlier backtest, run again after the open
        (lambda db: _run(db, "backtest", EVENING - 99 * HOUR, CUTOFF + HOUR),
         "gap_runs"),
        (lambda db: _run(db, "backtest", EVENING - 99 * HOUR, EVENING - 98 * HOUR,
                         "running"), "gap_runs"),
        (lambda db: _run(db, "news", CUTOFF, CUTOFF + HOUR), "fill"),
        (lambda db: _run(db, "backtest", CUTOFF + 12 * HOUR, CUTOFF + 13 * HOUR),
         "fill"),
    ],
    ids=[
        "read a later event", "no event id", "analyze after the open",
        "analyze failed after the open", "analyze killed", "analyze skipped",
        "analyze failed before the open", "repair in the gap",
        "backtest before the open", "backtest across the open",
        "backtest without an end", "backtest run again",
        "backtest running again", "not a recompute", "backtest the id would show",
    ],
)  # fmt: skip
def test_the_industry_scores_need_evidence(past, clock, change, status):
    with Session(past) as db:
        change(db)
        db.commit()
        # group_hit_rate.py reads the days without a copy by the same rule
        con = db.connection().connection.driver_connection
        item = next(d for d in hit_rate.score_days(con, SESSIONS) if d.day == T)
        members = hit_rate.members_on(hit_rate.board_memberships(con, INDUSTRY), T)
        ours = {k: set(ids) for k, ids in rs.members_on(db, T, INDUSTRY).items()}
    assert plan_of(past, clock, INDUSTRY)["status"] == status
    assert (item.status, bool(item.gap_runs)) == (
        "saved" if status in ("fill", "gap_runs") else status,
        status == "gap_runs",
    )
    assert members == ours and len(ours) > 1


def test_the_evenings_flow_comes_first(past, clock):
    def flow(when, first):
        order = [first, *(g for g in ("ind_a", "ind_b", "ind_c") if g != first)]
        return WorkbenchFlow(
            trading_date=T, version=f"v{when}", computed_at=when,
            payload_json={"boards": {"industry": {"groups": [
                {"group_id": g, "rank": k, "rs_20d": k / 10, "members": 3}
                for k, g in enumerate(order, 1)
            ]}}},
        )  # fmt: skip

    with Session(past) as db:
        db.add(flow(EVENING, "ind_b"))
        db.add(flow(CUTOFF, "ind_c"))  # stored again after the open
        db.commit()
    found = plan_of(past, clock, INDUSTRY)
    assert (found["basis"], found["top"][0]) == ("workbench_flows", "ind_b")
    assert found["rank_mismatches"] == 2  # against the score rows
    worker_rs.run_rank_snapshot_backfill(apply=True)
    assert rows(past)[(T, INDUSTRY)]["groups_json"][0] == {
        "group_id": "ind_b", "rank": 1, "score": None, "excess_20d": 0.1,
        "member_count": 3, "eligible_members": None, "members": None,
    }  # fmt: skip


@pytest.mark.parametrize("minutes, status", [(-1, "fill"), (0, "recomputed")])
def test_the_theme_heat_needs_its_time(past, clock, minutes, status):
    with Session(past) as db:
        db.scalar(select(ThemeHeatRun)).computed_at = CUTOFF + timedelta(
            minutes=minutes
        )
        db.commit()
    assert plan_of(past, clock, THEME)["status"] == status


def test_a_day_before_its_cutoff_is_not_the_backfills(past, clock):
    clock.now = CUTOFF - timedelta(minutes=1)
    assert plan_of(past, clock, INDUSTRY)["status"] == "still_open"
    assert worker_rs.run_rank_snapshot_backfill(apply=True)["records"] == 0


# --- the command ----------------------------------------------------------------------------------


def test_the_cli(engine, clock, monkeypatch, capsys):
    def run(*argv):
        monkeypatch.setattr(sys, "argv", ["worker.cli", "rank-snapshot", *argv])
        cli.main()
        return json.loads(capsys.readouterr().out)

    assert run("--date", T.isoformat())["records"] == 2
    assert run("--backfill")["applied"] is False
    assert run("--backfill", "--apply")["applied"] is True
    clock.now = CUTOFF
    assert run("--date", T.isoformat())["status"] == "no_data"  # exit 0
    for argv in ([], ["--apply"], ["--date", "2026-12-14", "--backfill"],
                 ["--date", "2026-12-14", "--apply"]):  # fmt: skip
        with pytest.raises(SystemExit) as exited:
            run(*argv)
        assert exited.value.code == 2


# --- the migration --------------------------------------------------------------------------------


def _made(engine) -> tuple:
    found = inspect(engine)
    with engine.connect() as connection:
        triggers = connection.execute(
            text(
                "SELECT name, sql FROM sqlite_master WHERE type = 'trigger' "
                "AND tbl_name = 'group_rank_snapshots' ORDER BY name"
            )
        ).all()
    columns = [
        (c["name"], str(c["type"]), c["nullable"])
        for c in found.get_columns("group_rank_snapshots")
    ]
    keys = [
        (k["name"], k["column_names"])
        for k in found.get_unique_constraints("group_rank_snapshots")
    ]
    return columns, keys, [tuple(row) for row in triggers]


def test_the_migration_goes_down_and_up_again_with_its_triggers(tmp_path):
    pytest.importorskip("alembic")
    from alembic import command
    from alembic.config import Config

    from app import migrations
    from app.migration_revisions import REVISIONS

    revision = "0088_group_rank_snapshots"
    previous = REVISIONS[REVISIONS.index(revision) - 1]
    engine = create_engine(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    enable_sqlite_foreign_keys(engine)
    config = Config(str(migrations.ALEMBIC_CONFIG_PATH))
    config.set_main_option(
        "script_location", str(Path(migrations.ALEMBIC_CONFIG_PATH).parent / "alembic")
    )
    config.attributes["connection"] = engine
    model = _engine()
    insert = f"INSERT INTO group_rank_snapshots ({COLUMNS}) VALUES " + values(
        1, T, INDUSTRY, "event_ids"
    )
    try:
        command.upgrade(config, revision)
        with engine.begin() as connection:  # 0001 made the table: a row in it goes
            connection.execute(text(insert.replace(":", r"\:")))
        command.downgrade(config, previous)
        assert "group_rank_snapshots" not in inspect(engine).get_table_names()
        command.upgrade(config, revision)
        made = _made(engine)
        assert made == _made(model)  # the migration's own table is the model's
        assert len(made[2]) == 3
        with engine.begin() as connection:
            connection.execute(text(insert.replace(":", r"\:")))
        for statement in (
            "DELETE FROM group_rank_snapshots",
            "UPDATE group_rank_snapshots SET basis = 'x'",
            insert.replace("INSERT", "INSERT OR REPLACE"),
        ):
            refused(engine, statement)
    finally:
        engine.dispose()
        model.dispose()
