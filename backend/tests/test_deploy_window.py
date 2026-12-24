"""tools/ops/morning_window.py: the morning window deploy.sh refuses (#1618).

The window is fixed in the helper, not read from the scheduler; these tests read serve's own
triggers, so a morning job moved out of the window fails here. The deploy itself, with a fake
clock and a fake calendar, is in test_deploy.py.
"""

from __future__ import annotations

import argparse
import importlib.util
import re
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from worker import ai_list, ai_short, job, notify, preopen, premarket_ai, serve

ROOT = Path(__file__).resolve().parents[2]
SMOKE = ROOT / "tools" / "compose" / "deploy_smoke.sh"
# The jobs of the morning list and its message: each must fire inside the window.
MORNING_JOBS = (
    "adr",
    "night",
    "preopen",
    "premarket-ai",
    "ai-list",
    "ai-short",
    "notify",
)
# The window starts this long before the first of them (#1792 decision 7974102230).
START_MARGIN = timedelta(minutes=1)
# notify's rounds took under a minute (12/16: 08:45:05 and 08:45:34); the window ends at
# least this long after its trigger.
NOTIFY_MARGIN = timedelta(minutes=5)
WEDNESDAY = date(2026, 12, 16)


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def mw():
    return _load(
        "morning_window_under_test", ROOT / "tools" / "ops" / "morning_window.py"
    )


@pytest.mark.parametrize(
    "now,line",
    [
        ("2026-12-16T08:09:59+08:00", "outside"),
        ("2026-12-16T08:10:00+08:00", "inside 2026-12-16 2026-12-16T08:50:01"),
        ("2026-12-16T08:45:16+08:00", "inside 2026-12-16 2026-12-16T08:50:01"),
        ("2026-12-16T08:50:00+08:00", "inside 2026-12-16 2026-12-16T08:50:01"),
        # A fraction of a second past 08:50:00 is still 08:50:00 to the second.
        ("2026-12-16T08:50:00.900+08:00", "inside 2026-12-16 2026-12-16T08:50:01"),
        ("2026-12-16T08:50:01+08:00", "outside"),
        # 12/16's deploy, as deploy.json records it (UTC).
        ("2026-12-16T00:45:16Z", "inside 2026-12-16 2026-12-16T08:50:01"),
        ("2026-12-16T00:45:16+00:00", "inside 2026-12-16 2026-12-16T08:50:01"),
        # Saturday and Sunday: no morning job runs.
        ("2026-12-19T08:30:00+08:00", "outside"),
        ("2026-12-20T08:30:00+08:00", "outside"),
        ("2026-12-21T08:30:00+08:00", "inside 2026-12-21 2026-12-21T08:50:01"),
        ("2026-12-16T20:30:00+08:00", "outside"),
    ],
)
def test_the_window_includes_both_ends_on_monday_to_friday(mw, now, line):
    assert mw.window(mw.taipei(now)) == line


@pytest.mark.parametrize("now", ["2026-12-16T08:30:00", "08:30", "tomorrow"])
def test_a_clock_without_an_offset_or_not_iso_exits_64(mw, now, capsys):
    assert mw.main(["window", now]) == 64
    assert capsys.readouterr().out == ""


def test_the_real_clock_answers_one_line(mw, capsys):
    assert mw.main(["window"]) == 0
    assert re.fullmatch(
        r"outside|inside \d{4}-\d\d-\d\d \d{4}-\d\d-\d\dT08:50:01\n?",
        capsys.readouterr().out.strip(),
    )


def _serve_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    serve.add_arguments(parser)
    return parser.parse_args([])


def test_every_morning_job_fires_inside_the_window(mw, monkeypatch):
    """A morning trigger moved out of 08:10-08:50 (or notify later than 08:45) fails here:
    move the window in morning_window.py, docs/RELEASE.md and docs/ops/WORKFLOW_REFERENCE.md
    deploy.sh 的拒絕條件 with it (#1618)."""

    monkeypatch.delenv("STOCK_MONITOR", raising=False)
    triggers = serve.triggers(_serve_args())
    start = datetime.combine(WEDNESDAY, mw.START, serve.TAIPEI)
    end = datetime.combine(WEDNESDAY, mw.END, serve.TAIPEI)
    day = datetime.combine(WEDNESDAY, datetime.min.time(), serve.TAIPEI)
    fired = {}
    for name in MORNING_JOBS:
        fired[name] = triggers[name].get_next_fire_time(None, day)
        assert fired[name] is not None, name
        assert start <= fired[name] <= end, f"{name} fires at {fired[name]:%H:%M}"
    assert start + START_MARGIN == min(fired.values()), (
        "the window does not start a minute before the first morning job"
    )
    assert fired["notify"] + NOTIFY_MARGIN <= end


# Each morning job's own limit: the run ends itself by then (adr and night: worker.job's).
TIME_LIMITS = {
    "adr": job.TIME_LIMIT_MINUTES["adr"],
    "night": job.TIME_LIMIT_MINUTES["night"],
    "preopen": preopen.TIME_LIMIT_MINUTES,
    "premarket-ai": premarket_ai.TIME_LIMIT_MINUTES,
    "ai-list": ai_list.TIME_LIMIT_MINUTES,
    "ai-short": ai_short.TIME_LIMIT_MINUTES,
    "notify": notify.TIME_LIMIT_MINUTES,
}


def test_every_morning_job_ends_by_its_limit_inside_the_window(mw, monkeypatch):
    """#1618 review: the trigger plus the job's own time limit is inside the window too, so
    raising a limit past 08:50 fails here."""

    monkeypatch.delenv("STOCK_MONITOR", raising=False)
    triggers = serve.triggers(_serve_args())
    end = datetime.combine(WEDNESDAY, mw.END, serve.TAIPEI)
    day = datetime.combine(WEDNESDAY, datetime.min.time(), serve.TAIPEI)
    assert set(TIME_LIMITS) == set(MORNING_JOBS)
    for name, limit in TIME_LIMITS.items():
        last = triggers[name].get_next_fire_time(None, day) + timedelta(minutes=limit)
        assert last <= end, f"{name} may run until {last:%H:%M}"


def _calendar_db(path: Path, *rows: tuple[str, str]) -> None:
    with closing(sqlite3.connect(path)) as connection:
        connection.execute(
            "CREATE TABLE trading_calendar_days (id INTEGER PRIMARY KEY, exchange TEXT, "
            "calendar_date DATE, year INTEGER, kind TEXT, name TEXT, description TEXT, "
            "source TEXT, collected_at DATETIME, raw_payload_id INTEGER)"
        )
        connection.executemany(
            "INSERT INTO trading_calendar_days (exchange, calendar_date, year, kind, name, "
            "description, source, collected_at, raw_payload_id) "
            "VALUES ('TWSE', ?, 2026, ?, 'x', '', 'twse_holiday_schedule', "
            "'2026-01-01 00:00:00', 1)",
            rows,
        )
        connection.commit()


@pytest.mark.parametrize(
    "day,rows,kind",
    [
        ("2026-12-16", (), "trading"),
        ("2026-12-16", (("2026-12-16", "closed"),), "closed"),
        # notify's rule: only closed skips the day (unknown is a session).
        ("2026-12-16", (("2026-12-16", "unknown"),), "trading"),
        ("2026-12-16", (("2026-12-17", "closed"),), "trading"),
        ("2026-12-19", (), "closed"),
    ],
)
def test_the_calendar_is_notifys_rule_on_the_stored_schedule(
    mw, tmp_path, capsys, day, rows, kind
):
    db = tmp_path / "stock.db"
    _calendar_db(db, *rows)
    assert mw.main(["calendar", day, str(db)]) == 0
    assert capsys.readouterr().out == f"{kind}\n"


def test_a_calendar_that_cannot_be_read_exits_2(mw, tmp_path, capsys):
    assert mw.main(["calendar", "2026-12-16", str(tmp_path / "none.db")]) == 2
    db = tmp_path / "stock.db"
    with closing(sqlite3.connect(db)) as connection:
        connection.execute("CREATE TABLE other (x)")
    assert mw.main(["calendar", "2026-12-16", str(db)]) == 2
    assert capsys.readouterr().out == ""


def test_the_deploy_smoke_gives_deploy_sh_its_quiet_clock_outside_the_window(mw):
    """CI's deploy smoke runs deploy.sh on the real clock; without DEPLOY_NOW a run in the
    morning window of a trading day would be refused (#1618 decision 7832281222)."""

    clock = _load(
        "smoke_clock_under_test", ROOT / "tools" / "compose" / "smoke_clock.py"
    )
    script = SMOKE.read_text(encoding="utf-8")
    assert 'quiet_now="$("$python" "$repo/tools/compose/smoke_clock.py" now' in script
    calls = [line for line in script.splitlines() if "tools/ops/deploy.sh" in line]
    calls = [line for line in calls if line.lstrip().startswith("PATH=")]
    assert calls, "deploy_smoke.sh no longer runs deploy.sh"
    for line in calls:
        assert 'DEPLOY_NOW="$quiet_now"' in line, line
    assert mw.window(mw.taipei(clock.QUIET_NOW)) == "outside"
    assert clock.main(["now"]) == 0
