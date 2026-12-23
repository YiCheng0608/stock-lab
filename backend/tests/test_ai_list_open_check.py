"""The evening's 今日不適用 check of the AI lists (Issue #1148 AC-1; both, #1234).

``worker.ai_list_open_check`` judges the picks of the two lists the page shows on
a session (short and hold) by that session's official bar with
``app.ai_list_score.open_check`` (the scoring's one function, #1147 決定
7238340331 第 2 點) and stores each
check once in ``ai_list_open_checks``.  The fixtures are test_ai_list_score's:
picks A (breakout, applicable), B (breakout opening over its no-chase price),
C (pullback), E (levels failed) and F (breakout opening under its stop).
"""

from __future__ import annotations

import json

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

import test_ai_list_score as score_fixtures
from test_ai_list_score import D, SESSIONS, display, reading
from test_premarket_score import L, bar, cli_main, dividend, instrument, path

from app import ai_list_score as score
from app.models import AiListOpenCheck, MarketBar
from worker import ai_list_open_check as check
from worker import pipeline, schedule_runs


@pytest.fixture
def engine():
    yield from score_fixtures.engine.__wrapped__()


@pytest.fixture
def db(engine):
    yield from score_fixtures.db.__wrapped__(engine)


@pytest.fixture
def world(db):
    """test_ai_list_score's stocks: the picks A B C E F and R."""

    return score_fixtures.world.__wrapped__(db)


def stored(db, day=None):
    query = select(AiListOpenCheck).order_by(AiListOpenCheck.id)
    if day is not None:
        query = query.where(AiListOpenCheck.check_date == day)
    return {row.symbol: row for row in db.scalars(query)}


def run(db, day):
    rows, counts = check.check_day(db, day)
    db.add_all(rows)
    db.commit()
    return rows, counts


def test_the_three_rules_on_d_are_stored_once_by_symbol(db, world):
    row = reading(db, world)
    rows, counts = run(db, D)
    checks = stored(db, D)
    # E's levels failed the check: nothing to judge.
    assert set(checks) == {"A", "B", "C", "F"}
    assert counts == {
        "picks": 4,
        "stored": 0,
        "waiting": 0,
        "not_applicable": 2,
        "readings": {"short": None, "hold": row.id},
        "skipped": {},
    }
    a, b, c, f = (checks[symbol] for symbol in "ABCF")
    # A: open 101 inside 100-102.
    assert (a.status, a.applicable, a.reason, a.conditions_json) == (
        "checked",
        True,
        None,
        [],
    )
    # B: a breakout opening 52 over its no-chase 51.
    assert (b.applicable, b.reason) == (False, "gap_above_entry_high")
    # C: a pullback, applicable.
    assert c.applicable is True
    # F: open 9.4 under the stop 9.5.
    assert (f.applicable, f.reason) == (False, "open_at_or_below_stop")
    for item in checks.values():
        assert (item.reading_id, item.list_date, item.check_version) == (
            row.id,
            row.list_date,
            check.CHECK_VERSION,
        )
        assert item.bar_source == "fixture" and item.corporate_action is False
    assert a.open == pytest.approx(101)


def test_a_stored_check_is_never_rewritten(db, world):
    reading(db, world)
    run(db, D)
    before = {symbol: row.id for symbol, row in stored(db, D).items()}
    # An official bar corrected later does not change what was stored.
    bar_row = db.scalar(
        select(MarketBar).where(
            MarketBar.instrument_id == world["B"].id, MarketBar.trading_date == D
        )
    )
    bar_row.open = 50.5
    db.commit()
    rows, counts = run(db, D)
    assert rows == [] and counts["stored"] == 4
    after = stored(db, D)
    assert {symbol: row.id for symbol, row in after.items()} == before
    assert after["B"].applicable is False
    assert db.scalar(select(func.count(AiListOpenCheck.id))) == 4


def test_the_check_is_the_scoring_function(db, world, monkeypatch):
    """The page's mark and the scoring call one function (no second copy)."""

    reading(db, world)
    seen = []
    real = score.open_check

    def spy(*args, **kwargs):
        seen.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(score, "open_check", spy)
    run(db, D)
    assert len(seen) == 4
    assert check.score is score


def test_an_ex_dividend_open_is_judged_on_the_list_date_basis(db, world):
    """H goes ex-dividend on D (factor 0.9): raw 45.9 is 51 on L's basis."""

    h = instrument(db, "H")
    path(db, h, 50, (45.9, 47.7, 45.45, 46.8), 46.8)
    dividend(db, h, D, 0.9)
    world["H"] = h
    picks = (
        (
            "H",
            False,
            "breakout",
            ["technical"],
            "medium",
            display("breakout", 50, 51.5, 47, 56),
            None,
        ),
    )
    reading(db, world, picks=picks)
    run(db, D)
    item = stored(db, D)["H"]
    assert item.applicable is True and item.open == pytest.approx(51)
    assert item.corporate_action is True


def test_a_stock_without_the_day_bar_waits_for_a_later_run(db, world):
    g = instrument(db, "G")
    bar(db, g, L, 20, 20, 20, 20)
    world["G"] = g
    picks = (
        (
            "G",
            False,
            "breakout",
            ["technical"],
            "medium",
            display("breakout", 20.5, 21, 19, 23),
            None,
        ),
    )
    reading(db, world, picks=picks)
    rows, counts = run(db, D)
    assert rows == [] and counts["waiting"] == 1
    bar(db, g, D, 21.5, 22, 21, 21.5)
    db.commit()
    rows, counts = run(db, D)
    assert [row.reason for row in rows] == ["gap_above_entry_high"]


def test_a_suspended_day_is_stored_as_no_open(db, world):
    reading(db, world)
    bar_row = db.scalar(
        select(MarketBar).where(
            MarketBar.instrument_id == world["A"].id, MarketBar.trading_date == D
        )
    )
    bar_row.is_suspended = True
    db.commit()
    run(db, D)
    a = stored(db, D)["A"]
    assert (a.status, a.applicable, a.reason) == ("no_data", None, "no_open")


def test_a_later_session_without_its_own_list_checks_the_shown_one(db, world):
    """D+1 has no list: the page shows D's, valid through SESSIONS[2]."""

    row = reading(db, world)
    rows, counts = run(db, SESSIONS[1])
    checks = stored(db, SESSIONS[1])
    assert counts["readings"]["hold"] == row.id
    # SESSIONS[1] opens flat: A 102 (not over 102), F 9.5 (at the stop).
    assert checks["A"].applicable is True
    assert (checks["F"].applicable, checks["F"].reason) == (
        False,
        "open_at_or_below_stop",
    )
    # Past valid_until nothing is checked.
    rows, counts = run(db, SESSIONS[3])
    assert rows == [] and counts["picks"] == 0


def test_a_day_without_any_list_writes_nothing(db, world):
    rows, counts = run(db, D)
    assert rows == [] and counts["readings"] == {"short": None, "hold": None}


# --- #1234: the short list too ---------------------------------------------------------


def test_both_lists_are_checked_each_pick_once(db, world):
    """#1234 AC-4: the short and hold lists the page shows are both judged; a stock on
    both is a row of each pick, and the short page reads its own row (not null)."""

    from app import ai_list

    hold = reading(db, world)
    short = reading(
        db, world, list_kind="short", version="ai_short_v1", with_rule_list=False
    )
    short.checks_json = {"horizon_end": SESSIONS[4].isoformat()}
    db.commit()
    rows, counts = run(db, D)
    assert counts["readings"] == {"short": short.id, "hold": hold.id}
    assert (counts["picks"], counts["not_applicable"]) == (8, 4)
    by_reading = {}
    for row in rows:
        by_reading.setdefault(row.reading_id, {})[row.symbol] = row.reason
    expected = {
        "A": None,
        "B": "gap_above_entry_high",
        "C": None,
        "F": "open_at_or_below_stop",
    }
    assert by_reading == {short.id: expected, hold.id: expected}
    for kind in ai_list.KINDS:
        page = ai_list.view(db, D, today=D, kind=kind)
        checks = {pick["symbol"]: pick["open_check"] for pick in page["picks"]}
        assert checks["B"]["text"] == "今日不適用（開盤高於不追價上限）", kind
        assert checks["A"]["applicable"] is True and checks["E"] is None, kind
    again, counts = run(db, D)
    assert again == [] and counts["stored"] == 8


def test_a_short_list_past_its_horizon_is_not_checked(db, world):
    """#1234: a short list after its last session (horizon_end) is not judged, as
    worker.intraday does not watch it; the hold list goes on."""

    hold = reading(db, world)
    short = reading(
        db, world, list_kind="short", version="ai_short_v1", with_rule_list=False
    )
    short.checks_json = {"horizon_end": D.isoformat()}
    db.commit()
    rows, counts = run(db, SESSIONS[1])
    assert {row.reading_id for row in rows} == {hold.id}
    # Not checked, so no reading of it: the reason instead (review 7397880695 建議 2).
    assert counts["readings"] == {"short": None, "hold": hold.id}
    assert counts["skipped"] == {"short": "past_horizon"}


def test_a_short_list_is_checked_on_its_last_session(db, world):
    """horizon_end is the short list's 5th session: that day is still checked."""

    short = reading(
        db, world, list_kind="short", version="ai_short_v1", with_rule_list=False
    )
    short.checks_json = {"horizon_end": SESSIONS[1].isoformat()}
    db.commit()
    rows, counts = run(db, SESSIONS[1])
    assert {row.reading_id for row in rows} == {short.id}
    assert counts["skipped"] == {}


def test_a_list_that_cannot_be_read_leaves_the_other_checked(
    db, world, monkeypatch, capsys
):
    """#1234 review 7397880695 必修 1: the short list raising does not cost the hold
    list its rows; the short one is skipped with a warning."""

    from app import ai_list

    hold = reading(db, world)
    reading(db, world, list_kind="short", version="ai_short_v1", with_rule_list=False)
    db.commit()
    shown = ai_list.shown_reading

    def broken(session, day, kind=ai_list.HOLD):
        if kind == ai_list.SHORT:
            raise RuntimeError("fixture short list")
        return shown(session, day, kind)

    monkeypatch.setattr(ai_list, "shown_reading", broken)
    rows, counts = run(db, D)
    assert {row.reading_id for row in rows} == {hold.id}
    assert len(stored(db, D)) == 4
    assert counts["readings"] == {"short": None, "hold": hold.id}
    assert counts["skipped"] == {"short": "unreadable:RuntimeError"}
    assert counts["picks"] == 4
    err = capsys.readouterr().err
    assert "warning: ai_list_open_check_v1 2026-12-02 list=short skipped:" in err


# --- the daily step and the CLI -------------------------------------------------------

REAL_STEP = schedule_runs._ai_list_open_check_step


@pytest.fixture
def daily_db(tmp_path, monkeypatch):
    from sqlalchemy import create_engine

    from app.db import enable_sqlite_foreign_keys
    from app.migrations import upgrade_database
    from worker import sources

    engine_ = create_engine(f"sqlite:///{tmp_path / 'check.db'}")
    enable_sqlite_foreign_keys(engine_)
    upgrade_database(engine_)
    factory = sessionmaker(bind=engine_, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr(pipeline, "SessionLocal", factory)
    monkeypatch.setattr(pipeline, "init_db", lambda: None)
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")
    yield factory
    engine_.dispose()


@pytest.mark.parametrize("broken", [False, True])
def test_the_real_daily_step_runs_after_the_scores_and_never_fails_the_run(
    daily_db, monkeypatch, capsys, broken
):
    from test_daily_schedule import DAY, Steps, runs

    Steps(monkeypatch)
    monkeypatch.setattr(schedule_runs, "_ai_list_open_check_step", REAL_STEP)
    assert "ai_list_open_check" in schedule_runs.NON_BLOCKING_STEPS
    # The short list's scores (#1233) come after it, then the fund holdings
    # (#1312), the bar count (#1665) and the workbench's stored flow (#1717).
    assert schedule_runs.DAILY_STEPS[-1] == "workbench_flow"
    assert schedule_runs.DAILY_STEPS[-5:-1] == (
        "ai_list_open_check",
        "ai_short_score",
        "fund_holdings",
        "market_counts",
    )
    if broken:

        def crash(*_args, **_kwargs):
            raise RuntimeError("fixture check crash")

        monkeypatch.setattr(check, "check_day", crash)
    result = pipeline.run_daily(DAY)
    assert result["status"] == "success"
    rows, by_run = runs(daily_db)
    step = by_run[rows[0].id]["ai_list_open_check"]
    assert by_run[rows[0].id]["ai_list_score"].sequence < step.sequence
    assert rows[0].status == "success" and rows[0].error is None
    err = capsys.readouterr().err
    if broken:
        assert step.status == "failed" and "fixture check crash" in step.error
        assert "warning: ai_list_open_check_v1 2026-09-04 failed: RuntimeError" in err
    else:
        assert (step.status, step.records, step.sequence) == ("success", 0, 22)


def test_the_cli_checks_a_day_and_a_dry_run_writes_nothing(
    engine, db, world, monkeypatch, capsys
):
    reading(db, world)
    db.commit()
    monkeypatch.setattr(
        pipeline, "SessionLocal", sessionmaker(bind=engine, expire_on_commit=False)
    )
    day = D.isoformat()
    assert cli_main(monkeypatch, "ai-list-open-check", "--date", day, "--dry-run") == 0
    dry = json.loads(capsys.readouterr().out)
    assert (dry["status"], dry["records"], dry["dry_run"]) == ("success", 0, True)
    assert {item["symbol"]: item["reason"] for item in dry["checks"]} == {
        "A": None,
        "B": "gap_above_entry_high",
        "C": None,
        "F": "open_at_or_below_stop",
    }
    assert db.scalar(select(func.count(AiListOpenCheck.id))) == 0
    assert cli_main(monkeypatch, "ai-list-open-check", "--date", day) == 0
    assert json.loads(capsys.readouterr().out)["records"] == 4
    assert cli_main(monkeypatch, "ai-list-open-check", "--date", day) == 0
    again = json.loads(capsys.readouterr().out)
    assert (again["records"], again["stored"]) == (0, 4)
