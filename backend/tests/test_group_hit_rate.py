"""#1833 group_hit_rate: the hot groups' hit rate (docs/spec/group_hit_rate.md).

In memory: a list date uses only the ranking and the members known before the
next session's open (AC-4), a ranking recomputed afterwards is counted and
left out, the hit, the random expectation and the simple ranking on made-up
returns, the consecutive misses.  On test_perf_panel's small copy: the command
reads it without writing it and its misses are perf_panel's own.
"""

from __future__ import annotations

import json
import shutil
import sys
from datetime import date, datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.json_storage import pack
from app.models import (
    Base,
    Event,
    GroupDailyScore,
    GroupMembership,
    GroupRankSnapshot,
    IngestionRun,
    Instrument,
    MarketBar,
    ScheduleRun,
    ScheduleRunStep,
    ThemeGroup,
    ThemeHeatRun,
    ThemeHeatScore,
    WorkbenchFlow,
)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_perf_panel as tpp  # noqa: E402

tool = tpp._tool("group_hit_rate")
pp = tool.pp

DAYS = [date(2026, 12, d) for d in (14, 15, 16, 17, 18, 21, 22, 23)]
D, NEXT = DAYS[1], DAYS[2]
GROUPS = ("ind_a", "ind_b", "ind_c", "ind_d", "ind_e", "ind_f", "ind_g")
THEMES = tuple(name.replace("ind", "theme") for name in GROUPS)


def at(day: date, hours: int, minutes: int = 0) -> datetime:
    """UTC-naive, as the database's times."""

    return datetime(day.year, day.month, day.day, hours, minutes)


def details(through: int | None, members: int = 3) -> dict:
    inputs = None if through is None else {"events_through_id": through}
    return {"member_count": members, "catalyst_inputs": inputs}


def add_event(db, event_id: int, when: datetime) -> None:
    db.add(Event(id=event_id, instrument_id=1, event_date=when.date(),
                 event_type="mops", title=f"e{event_id}", source="test",
                 collected_at=when))  # fmt: skip


def add_analyze(db, day: date, when: datetime) -> None:
    run = ScheduleRun(job="daily", target_date=day, status="success", started_at=when)
    db.add(run)
    db.flush()
    db.add(ScheduleRunStep(schedule_run_id=run.id, step="analyze", status="success",
                           finished_at=when))  # fmt: skip


def world(db: Session) -> None:
    """Both boards on every day, computed that evening; one event an evening,
    collected before the scores (its id is the largest they read)."""

    for i in range(1, 22):
        db.add(Instrument(id=i, exchange="TWSE", symbol=f"{1000 + i}", name=f"N{i}",
                          instrument_type="stock", status="active"))  # fmt: skip
    for names, kind in ((GROUPS, "official_industry"), (THEMES, "theme")):
        for k, name in enumerate(names):
            db.add(ThemeGroup(id=name, name=name, group_type=kind))
            for i in range(3 * k + 1, 3 * k + 4):
                db.add(GroupMembership(group_id=name, instrument_id=i,
                                       valid_from=date(2026, 1, 1)))  # fmt: skip
    for k, day in enumerate(DAYS, start=1):
        add_event(db, k, at(day, 13, 31))
        add_analyze(db, day, at(day, 13, 40))
        run = ThemeHeatRun(trading_date=day, version="theme_heat_v1",
                           status="computed", news_status="available",
                           computed_at=at(day, 13, 45))  # fmt: skip
        db.add(run)
        db.flush()
        for rank, (name, theme) in enumerate(zip(GROUPS, THEMES), start=1):
            db.add(GroupDailyScore(
                group_id=name, trading_date=day, rank=rank, score=90.0 - rank,
                relative_return_20d=rank / 100, eligible_members=3,
                details_json=details(k)))  # fmt: skip
            db.add(ThemeHeatScore(
                run_id=run.id, trading_date=day, group_id=theme,
                version="theme_heat_v1", rank=rank, heat=0.5, quality="complete",
                member_count=3, eligible_members=3,
                components_json={"excess_20d": {"raw": rank / 100}}))  # fmt: skip


@pytest.fixture
def db():
    engine = create_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        world(session)
        session.commit()
        yield session
    engine.dispose()


def raw(db: Session):
    db.commit()
    return db.connection().connection.driver_connection


def boards(db: Session) -> dict[tuple[str, date], tool.BoardDay]:
    con = raw(db)
    found = tool.score_days(con, DAYS) + tool.theme_days(con, DAYS)
    return {(item.board, item.day): item for item in found}


def lists_of(db: Session, day: date) -> dict:
    """What the report uses of ``day``: both boards' lists and members."""

    found = boards(db)
    con = raw(db)
    out = {}
    for board in tool.BOARDS:
        item = found[(board, day)]
        out[board] = (
            item.status,
            item.source,
            tool.top_groups(item.groups),
            tool.simple_groups(item.groups),
            tool.members_on(tool.board_memberships(con, board), day),
        )
    return out


# --- AC-4: only what was known before the next session's open ------------------------


def test_every_evening_is_its_own(db):
    found = boards(db)
    assert len(found) == 2 * len(DAYS)
    assert {item.status for item in found.values()} == {tool.SAVED}
    first = lists_of(db, D)
    assert first["industry"][2] == list(GROUPS[:5])
    # the simple ranking is the same groups by the 20-session excess
    assert first["industry"][3] == list(reversed(GROUPS))[:5]
    assert first["theme"][2] == list(THEMES[:5])
    assert first["industry"][4]["ind_a"] == {1, 2, 3}


def test_later_data_does_not_change_a_list_date(db):
    before = lists_of(db, D)
    for row in db.scalars(
        select(GroupDailyScore).where(GroupDailyScore.trading_date > D)
    ):
        row.rank, row.relative_return_20d = 8 - row.rank, -row.relative_return_20d
    for row in db.scalars(
        select(ThemeHeatScore).where(ThemeHeatScore.trading_date > D)
    ):
        row.rank = 8 - row.rank
        row.components_json = {"excess_20d": {"raw": -1.0}}
    for table in ("ind_a", "theme_a"):
        left = db.scalar(
            select(GroupMembership).where(
                GroupMembership.group_id == table, GroupMembership.instrument_id == 1
            )
        )
        left.valid_to = D  # its last day is D
        db.add(GroupMembership(group_id=table, instrument_id=21, valid_from=NEXT))
    for day in DAYS:
        if day > D:
            db.add(MarketBar(instrument_id=1, trading_date=day, open=1, high=1, low=1,
                             close=999, adj_close=999, volume=1,
                             source="test"))  # fmt: skip
    assert lists_of(db, D) == before
    after = lists_of(db, NEXT)
    assert after["industry"][4]["ind_a"] == {2, 3, 21}
    assert after["industry"][2] == list(reversed(GROUPS))[:5]


def recompute(db: Session, day: date, through: int | None) -> None:
    """The rows of ``day`` overwritten in place, as a rebuild does."""

    for row in db.scalars(
        select(GroupDailyScore).where(GroupDailyScore.trading_date == day)
    ):
        row.rank, row.details_json = 8 - row.rank, details(through)


def snapshot(day: date, when: datetime, version: str = "workbench_flow_v2", **ranks):
    rows = [
        {"group_id": name, "rank": ranks.get(name, k), "rs_20d": k / 100, "members": 3}
        for k, name in enumerate(GROUPS, start=1)
    ]
    return WorkbenchFlow(trading_date=day, version=version, computed_at=when,
                         payload_json={"boards": {"industry": {"groups": rows}}})  # fmt: skip


def test_a_ranking_recomputed_later_is_left_out(db):
    recompute(db, D, through=6)  # it read an event collected days later
    item = boards(db)[("industry", D)]
    assert item.status == tool.RECOMPUTED and item.groups == {}


def test_an_old_event_read_again_later_is_no_later_event(db):
    """The TPEx suspension history is re-read every day: the stored row keeps
    its id and event_date and gets a new collected_at (PR #1847 review)."""

    db.add(Event(id=100, instrument_id=1, event_date=date(2020, 1, 2),
                 event_type="suspension", title="old", source="test",
                 collected_at=at(DAYS[-1], 13, 31)))  # fmt: skip
    db.get(Event, 1).collected_at = at(DAYS[-1], 13, 31)
    found = boards(db)
    assert {found[("industry", day)].status for day in DAYS} == {tool.SAVED}
    # recomputed days later: still seen
    recompute(db, D, through=100)
    assert boards(db)[("industry", D)].status == tool.RECOMPUTED


def test_the_compressed_rows_read_the_same(db):
    """Stage 1 and 2 of app.json_storage: the column may hold a blob (#1615)."""

    before = lists_of(db, D)
    con = raw(db)
    con.create_function("test_pack", 1, lambda value: pack(value + " " * 200))
    con.execute("update group_daily_scores set details_json = test_pack(details_json)")
    kinds = con.execute("select distinct typeof(details_json) from group_daily_scores")
    assert kinds.fetchall() == [("blob",)]
    assert lists_of(db, D) == before


def test_a_recompute_before_the_open_is_still_known(db):
    """12-08 of #1357: recomputed at 00:46, before the next open."""

    recompute(db, D, through=2)
    item = boards(db)[("industry", D)]
    assert item.status == tool.SAVED
    assert tool.top_groups(item.groups) == list(reversed(GROUPS))[:5]


def test_the_evening_snapshot_stands_in(db):
    recompute(db, D, through=6)
    db.add(snapshot(D, at(D, 13, 50), ind_g=0))
    item = boards(db)[("industry", D)]
    assert (item.status, item.source) == (tool.SAVED, "workbench_flows")
    assert tool.top_groups(item.groups)[0] == "ind_g"
    # stored again after the open (workbench-flow --since): not the evening's
    db.scalar(select(WorkbenchFlow)).computed_at = at(NEXT, 1)
    assert boards(db)[("industry", D)].status == tool.RECOMPUTED


def test_the_latest_snapshot_before_the_open_is_read(db):
    recompute(db, D, through=6)
    db.add(snapshot(D, at(D, 13, 50), "workbench_flow_v1", ind_g=0))
    db.add(snapshot(D, at(D, 14, 50), "workbench_flow_v2", ind_f=0))
    db.add(snapshot(D, at(NEXT, 5), "workbench_flow_v3", ind_e=0))
    assert tool.top_groups(boards(db)[("industry", D)].groups)[0] == "ind_f"


def test_a_snapshot_with_other_ranks_is_listed(db):
    db.add(snapshot(D, at(D, 13, 50), ind_g=1, ind_a=7))
    item = boards(db)[("industry", D)]
    assert item.source == "group_daily_scores" and item.rank_mismatches == 2
    assert boards(db)[("industry", NEXT)].rank_mismatches is None


def test_a_day_without_evidence_is_unknown(db):
    recompute(db, D, through=None)
    assert boards(db)[("industry", D)].status == tool.UNKNOWN


def test_a_second_analyze_after_the_open_is_a_recompute(db):
    """The event id cannot see it: no event came in between."""

    add_analyze(db, D, at(NEXT, 3))
    assert boards(db)[("industry", D)].status == tool.RECOMPUTED


def test_a_day_whose_analyze_is_not_recorded_is_unknown(db):
    run = db.scalar(select(ScheduleRun).where(ScheduleRun.target_date == D))
    run.job = "news"
    assert boards(db)[("industry", D)].status == tool.UNKNOWN


def test_a_run_in_the_hole_is_counted(db):
    """決定 8003165996 第 3 點: after the open, before the next event."""

    def add_run(kind, when):
        db.add(IngestionRun(run_type=kind, source="t", run_date=D, status="success",
                            started_at=when, finished_at=when))  # fmt: skip

    add_run("industry_repair", at(NEXT, 3))
    add_run("news", at(NEXT, 3))  # not a recompute
    add_run("backtest", at(D, 14))  # before the open
    add_run("backtest", at(NEXT, 14))  # after the event: the id would show it
    found = boards(db)
    assert found[("industry", D)].status == tool.SAVED
    assert found[("industry", D)].gap_runs == ["industry_repair"]
    assert found[("industry", DAYS[0])].gap_runs == []


# --- the evening's own copy (#1848) --------------------------------------------------


def kept(board: str, names, members: dict | None, basis="daily") -> GroupRankSnapshot:
    """``names`` in rank order, as app.rank_snapshot stores an evening."""

    return GroupRankSnapshot(
        trading_date=D, board=board, source_version="v", basis=basis,
        freeze_at=at(NEXT, 1), captured_at=at(D, 14),
        groups_json=[
            {"group_id": name, "rank": k, "score": 1.0, "excess_20d": k / 100,
             "member_count": 3, "eligible_members": 3,
             "members": None if members is None else members.get(name, [])}
            for k, name in enumerate(names, start=1)
        ])  # fmt: skip


@pytest.fixture
def evening(db):
    """The table's triggers take no row past its cutoff: the database's clock is D's."""

    con = db.connection().connection.driver_connection
    con.create_function("datetime", 1, lambda _now: str(at(D, 14)))


def members_of(db: Session, item) -> dict[str, set[int]]:
    return tool.day_members(item, tool.board_memberships(raw(db), item.board))


@pytest.mark.parametrize(("board", "names"), [("industry", GROUPS), ("theme", THEMES)])
def test_the_evenings_copy_is_read_first(db, evening, board, names):
    recompute(db, D, through=6)
    db.scalar(select(ThemeHeatRun).where(ThemeHeatRun.trading_date == D)
              ).computed_at = at(NEXT, 5)  # fmt: skip
    assert boards(db)[(board, D)].status == tool.RECOMPUTED
    db.add(kept(board, names, {names[0]: [1, 2, 3]}))
    found = boards(db)
    item = found[(board, D)]
    assert (item.status, item.source) == (tool.SAVED, "group_rank_snapshots/daily")
    assert tool.top_groups(item.groups) == list(names[:5])
    assert tool.simple_groups(item.groups) == list(reversed(names))[:5]
    # the other days and the other board are read as before
    assert len(found) == 2 * len(DAYS)
    assert found[(board, NEXT)].members is None
    other = "theme" if board == "industry" else "industry"
    assert found[(other, D)].status == tool.RECOMPUTED
    # nothing of D but the copy: still a list date, and --end leaves it out
    con = raw(db)
    con.execute("delete from group_daily_scores")
    con.execute("delete from theme_heat_scores")
    con.execute("delete from theme_heat_runs")
    read = {"industry": tool.score_days, "theme": tool.theme_days}[board]
    assert [d.day for d in read(con, DAYS)] == [D]
    assert read(con, DAYS, DAYS[0]) == []


def test_a_member_added_backwards_later_is_not_in_the_evenings_list(db, evening):
    """#1833 回報 8006112687: ``valid_from`` in the past, no time of writing."""

    db.add(kept("industry", GROUPS, {name: [3 * k + 1, 3 * k + 2, 3 * k + 3]
                                     for k, name in enumerate(GROUPS)}))  # fmt: skip
    db.add(kept("theme", THEMES, None, basis="theme_heat_runs"))
    before = boards(db)
    kept_then = members_of(db, before[("industry", D)])
    assert kept_then["ind_a"] == {1, 2, 3}
    for name in ("ind_a", "theme_a"):
        db.add(GroupMembership(group_id=name, instrument_id=21,
                               valid_from=date(2026, 1, 1)))  # fmt: skip
    after = boards(db)
    assert members_of(db, after[("industry", D)]) == kept_then
    # a day without a list, and a backfilled row, go by the memberships
    assert members_of(db, after[("industry", NEXT)])["ind_a"] == {1, 2, 3, 21}
    assert after[("theme", D)].source == "group_rank_snapshots/theme_heat_runs"
    assert members_of(db, after[("theme", D)])["theme_a"] == {1, 2, 3, 21}


def test_theme_heat_computed_after_the_open_is_left_out(db):
    run = db.scalar(select(ThemeHeatRun).where(ThemeHeatRun.trading_date == D))
    run.computed_at = at(NEXT, 1)  # 09:00 in Taipei
    assert boards(db)[("theme", D)].status == tool.RECOMPUTED
    run.computed_at = at(NEXT, 0, 59)
    assert boards(db)[("theme", D)].status == tool.SAVED


def test_the_cutoff_is_the_next_sessions_open():
    friday, monday = date(2026, 12, 18), date(2026, 12, 21)
    assert tool.ranking_cutoff(friday, monday) == at(monday, 1)  # 09:00 Taipei
    # no next session known: never later than the real open
    assert tool.ranking_cutoff(friday, None) == at(date(2026, 12, 19), 1)
    assert tool.cutoffs([friday], [friday, monday]) == {friday: at(monday, 1)}


def test_the_end_leaves_later_list_dates_out(db):
    con = raw(db)
    assert [d.day for d in tool.score_days(con, DAYS, D)] == DAYS[:2]
    assert [d.day for d in tool.theme_days(con, DAYS, D)] == DAYS[:2]


# --- the hit, the random draw and the simple ranking ----------------------------------


def board_day(ranks: dict[str, int | None], momentum: dict[str, float]):
    groups = {k: tool.Group(r, momentum.get(k)) for k, r in ranks.items()}
    return tool.BoardDay("industry", D, tool.SAVED, "t", groups)


def test_the_hit_rate_by_hand():
    names = "abcdefg"
    members = {n: {10 * k, 10 * k + 1, 10 * k + 2} for k, n in enumerate(names)}
    value = dict(zip(names, (0.07, 0.06, 0.03, 0.04, 0.01, 0.05, 0.02)))
    returns = {i: value[n] for n, ids in members.items() for i in ids}
    item = board_day(
        {n: k for k, n in enumerate(names, start=1)},
        {n: k for k, n in enumerate(names)},
    )
    row = tool.evaluate(item, members, returns, 0.05)
    # the median is d's 4%: a and b are above it, d ties and is no hit
    assert row["median_return"] == pytest.approx(0.04)
    assert row["hit_rate"] == pytest.approx(2 / 5)
    assert row["random_rate"] == pytest.approx(3 / 7)  # not 50%
    # by momentum g f e d c: only f is above
    assert row["simple"] == list("gfedc")
    assert row["simple_rate"] == pytest.approx(1 / 5)
    assert row["overlap"] == 3
    assert row["vs_median"] == pytest.approx(0.002)
    assert row["vs_index"] == pytest.approx(-0.008)
    assert row["beat_index"] == pytest.approx(2 / 5)


def test_a_group_short_of_members_is_dropped_not_replaced():
    names = "abcdef"
    members = {n: {10 * k, 10 * k + 1, 10 * k + 2} for k, n in enumerate(names)}
    returns = {i: k / 100 for k, n in enumerate(names) for i in members[n]}
    del returns[0]  # a keeps two members with a return
    item = board_day({n: k for k, n in enumerate(names, start=1)}, {})
    row = tool.evaluate(item, members, returns, None)
    assert row["top"] == list("abcde") and row["top_dropped"] == 1
    assert row["groups"] == 5
    # b..f are 1..5%, the median 3%: of b c d e only e is above (d is it)
    assert row["hit_rate"] == pytest.approx(1 / 4)
    assert row["simple_rate"] is None and row["vs_index"] is None
    assert tool.evaluate(item, members, {}, None) is None


def test_equal_ranks_and_values_go_by_the_group_id():
    item = board_day({"b": 1, "a": 1, "c": None}, {"b": 0.1, "a": 0.1, "c": 0.9})
    assert tool.top_groups(item.groups) == ["a", "b"]
    assert tool.simple_groups(item.groups) == ["a", "b"]  # c has no rank


def summary_row(**changed) -> dict:
    row = {"hit_rate": 0.6, "random_rate": 0.5, "simple_rate": 0.4, "overlap": 2,
           "vs_median": 0.01, "vs_index": 0.02, "beat_index": 0.8,
           "index_return": 0.0, "top_dropped": 0}  # fmt: skip
    return {**row, **changed}


def test_few_independent_samples_are_said():
    part = tool.summarize([summary_row() for _ in range(49)], 5)
    assert part["independent"] == 9 and part["status"] == tool.INSUFFICIENT
    assert part["vs_random"] == pytest.approx(0.1)
    assert part["milestone"] is None
    part = tool.summarize([summary_row() for _ in range(60)], 5)
    assert part["status"] == "listed" and part["milestone"] == 60
    empty = tool.summarize([], 20)
    assert empty["hit_rate"] is None and empty["status"] == tool.INSUFFICIENT


def test_a_difference_is_of_the_days_with_both():
    rows = [summary_row(hit_rate=1.0, simple_rate=None), summary_row()]
    part = tool.summarize(rows, 5)
    assert part["hit_rate"] == pytest.approx(0.8)
    assert part["vs_simple"] == pytest.approx(0.2)


def test_the_first_line_says_whether_anything_can_be_concluded():
    few, many = {"status": tool.INSUFFICIENT}, {"status": "listed"}
    first = {"industry": {"name": "產業榜", "holds": {"5": few, "10": few}}}
    assert tool.conclusion(first).startswith("不能下結論")
    first["industry"]["holds"]["5"] = many
    assert "產業榜 5 日" in tool.conclusion(first)


def test_when_the_samples_are_enough():
    # 3 usable list dates, the copy's last session is index 9; K = 1 needs 10
    # matured: two are, the third matures next session, then one a session
    last = date(2026, 12, 24)
    ready = tool.ready_date([7, 8, 9], 9, 9, last, 1, {date(2026, 12, 25)})
    # 8 more sessions; 12-25 is a holiday
    assert ready == date(2027, 1, 6)
    assert tool.ready_date(range(20), 30, 30, last, 1, set()) == last
    # --end two sessions earlier: the two after it are list dates to come
    assert tool.ready_date([7], 7, 9, last, 1, {date(2026, 12, 25)}) == ready


def test_a_filled_index_open_is_none(db):
    db.add(Instrument(id=99, exchange="TWSE", symbol="TAIEX", name="TAIEX",
                      instrument_type="index", status="active"))  # fmt: skip
    rows = (("twse_index_ohlcv", None), ("twse_index", None),
            ("test", "synthetic_index"))  # fmt: skip
    for day, (source, reason) in zip(DAYS, rows):
        db.add(MarketBar(instrument_id=99, trading_date=day, open=100, high=101,
                         low=99, close=100, adj_close=100, volume=0, source=source,
                         turnover_reason=reason))  # fmt: skip
    assert tool.index_opens(raw(db)) == {DAYS[0]: 100.0}


# --- the misses -------------------------------------------------------------------------


def test_the_consecutive_misses_look_back_only():
    dates = DAYS[:5]

    def miss(k, symbol):
        return {"exchange": "TWSE", "symbol": symbol, "list_date": dates[k].isoformat()}

    rows = [miss(0, "1"), miss(1, "1"), miss(3, "1"), miss(4, "1"), miss(1, "2")]
    tool.add_streaks(rows, dates)
    assert [row["streak"] for row in rows] == [1, 2, 1, 2, 1]
    # a later miss does not change an earlier date's count
    fewer = [dict(row) for row in rows[:2]]
    tool.add_streaks(fewer, dates)
    assert [row["streak"] for row in fewer] == [1, 2]


# --- the command on test_perf_panel's copy ---------------------------------------------

copy_db = tpp.copy_db


def ranked_copy(source: Path, target: Path) -> Path:
    """The copy with the three industries ranked every list date."""

    shutil.copyfile(source, target)
    engine = create_engine(f"sqlite:///{target}")
    with Session(engine) as db:
        for k, day in enumerate(tpp.LIST_DATES, start=1):
            add_event(db, k, at(day, 13, 31))
            add_analyze(db, day, at(day, 13, 40))
            for rank, name in enumerate(("ind_c", "ind_a", "ind_b"), start=1):
                db.add(GroupDailyScore(
                    group_id=name, trading_date=day, rank=rank,
                    relative_return_20d=rank / 100, eligible_members=3,
                    details_json=details(k)))  # fmt: skip
        db.commit()
    engine.dispose()
    return target


def test_the_command_and_perf_panels_misses(copy_db, tmp_path, monkeypatch, capsys):
    db = ranked_copy(copy_db, tmp_path / "stock.db")
    before = tpp.digest(db)
    tpp.run_tool(db, tmp_path / "panel", monkeypatch)
    # the run points app.config at the copy (research_report.load_actions)
    monkeypatch.setenv("STOCK_DATA_DIR", str(tmp_path / "production"))
    out = tmp_path / "out"
    argv = ["--db", str(db), "--out", str(out), "--min-free-gb", "0"]
    assert tool.main(argv) == 0
    assert tpp.digest(db) == before
    tables = json.loads((out / "tables.json").read_text(encoding="utf-8"))

    # AC-3: the reasons are perf_panel's own rows, with the streak beside them
    panel = [
        row for row in tpp.rows_of(tmp_path / "panel" / "misses.csv")
        if row["group"] == "ai"
    ]  # fmt: skip
    mine = tpp.rows_of(out / "misses.csv")
    assert panel and [{k: row[k] for k in pp.MISS_FIELDS} for row in mine] == panel
    short = tables["misses"]["short"]["holds"]["5"]
    # 2009 is the best every day and never bought: as long as the list dates
    # (perf_panel's column holds the days without a decision too)
    assert short["longest"][0]["streak"] == short["matured"]
    days = [
        row for row in tpp.rows_of(out / "miss_days.csv")
        if row["kind"] == "short" and row["hold"] == "5"
    ]  # fmt: skip
    assert len(days) == short["matured"]
    assert sum(int(row["total"]) for row in days) == short["total"]
    assert sum(short["reasons"].values()) == short["total"]

    industry = tables["boards"]["industry"]
    assert industry["status"]["saved"] == len(tpp.LIST_DATES)
    assert industry["member_mismatch_days"] == {}
    part = industry["holds"]["5"]
    matured = [
        d for d in tpp.LIST_DATES if tpp.SESSIONS.index(d) + 5 < len(tpp.SESSIONS)
    ]
    assert part["matured"] == len(matured)
    assert part["matured"] + part["immature"] == len(tpp.LIST_DATES)
    assert part["random_rate"] == pytest.approx(1 / 3)
    row = tpp.rows_of(out / "group_days.csv")[0]
    assert row["buy_date"] == tpp.next_session(tpp.LIST_DATES[0]).isoformat()
    assert row["sell_date"] == tpp.SESSIONS[
        tpp.SESSIONS.index(tpp.LIST_DATES[0]) + 5
    ].isoformat()  # fmt: skip
    # TAIEX gains a point a session, bought at the open: K - 1 points
    start = 18000 + tpp.SESSIONS.index(tpp.LIST_DATES[0]) + 1
    assert float(row["index_return"]) == pytest.approx(4 / start)
    assert tables["boards"]["theme"]["stored_days"] == 0

    summary = (out / "summary.md").read_text(encoding="utf-8").splitlines()
    assert summary[2].startswith("**不能下結論")
    assert "獨立樣本滿 10 的時間" in summary[4]


def test_the_command_reads_to_the_end_only(copy_db, tmp_path, monkeypatch):
    db = ranked_copy(copy_db, tmp_path / "stock.db")
    research = tool.lib._load("backtest_research")
    monkeypatch.setattr(research, "daily_window_problem", lambda now: None)
    monkeypatch.setenv("STOCK_DATA_DIR", str(tmp_path / "production"))
    last = tpp.LIST_DATES[4]
    out = tmp_path / "out"
    argv = ["--db", str(db), "--out", str(out), "--min-free-gb", "0"]
    assert tool.main([*argv, "--end", last.isoformat()]) == 0
    tables = json.loads((out / "tables.json").read_text(encoding="utf-8"))
    # the returns still read past it: all five are matured
    assert tables["boards"]["industry"]["holds"]["5"]["matured"] == 5
    assert tables["misses"]["short"]["holds"]["5"]["matured"] == 5
    # the sessions between --end and the copy's last count as list dates to come
    at_ = [tpp.SESSIONS.index(day) for day in tpp.LIST_DATES[:5]]
    end = len(tpp.SESSIONS) - 1
    ready = tool.ready_date(at_, at_[-1], end, tpp.SESSIONS[-1], 5, set())
    industry = tables["boards"]["industry"]["holds"]["5"]
    assert industry["ready_about"] == ready.isoformat()
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "整天不算的名單日：5 日 0、10 日 0、20 日 0" in summary
    assert max(row["list_date"] for row in tpp.rows_of(out / "misses.csv")) == (
        last.isoformat()
    )


def test_the_command_refuses_production(copy_db, tmp_path, monkeypatch, capsys):
    research = tool.lib._load("backtest_research")
    monkeypatch.setattr(research, "daily_window_problem", lambda now: None)
    monkeypatch.setenv("STOCK_DATA_DIR", str(copy_db.parent))
    argv = ["--db", str(copy_db), "--out", str(tmp_path / "o"), "--min-free-gb", "0"]
    assert tool.main(argv) == 2
    assert "STOCK_DATA_DIR" in json.loads(capsys.readouterr().out)["refused"][0]
    assert not (tmp_path / "o").exists()
