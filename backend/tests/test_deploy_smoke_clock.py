"""The deploy smoke's scheduler fires no trigger while the smoke runs (#1531).

tools/compose/deploy_smoke.sh deploys a throwaway origin whose scheduler runs
``worker.cli serve``. On the real clock a trigger could fire during the smoke and hold
the lock a step expects free or the test job's: the CI compose job went red four times
(the 21:30 daily, news at 08:00, the watchdog at :15). These tests read the scheduler
command the smoke deploys (docker-compose.yml, as the smoke rewrites it) and serve's
own triggers, so a new trigger near the quiet clock fails here too.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from worker import job, serve

ROOT = Path(__file__).resolve().parents[2]
SMOKE = ROOT / "tools" / "compose" / "deploy_smoke.sh"
COMPOSE = ROOT / "docker-compose.yml"
TAIPEI = job.TAIPEI
# What deploy_smoke.sh runs on its throwaway origin before the commit (#1531).
REWRITE = '"$python" "$repo/tools/compose/smoke_clock.py" rewrite "$work/src/docker-compose.yml"'
SEED_DAY = '\' "$quiet_day"'
# A real week the smoke could start in, Monday to Sunday.
WEEK = datetime(2026, 12, 7, tzinfo=TAIPEI)
EARLY = timedelta(seconds=5)


def _clock():
    spec = importlib.util.spec_from_file_location(
        "smoke_clock", ROOT / "tools" / "compose" / "smoke_clock.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _scheduler_command(compose: str) -> list[str]:
    """The scheduler service's command in COMPOSE (docker-compose.yml's text)."""

    service = compose.split("\n  scheduler:\n", 1)[1]
    for line in service.splitlines():
        if line.startswith("    command: "):
            return json.loads(line.removeprefix("    command: "))
    raise AssertionError("docker-compose.yml: the scheduler has no command")


def smoke_serve_argv() -> list[str]:
    """The scheduler command deploy_smoke.sh deploys: the compose file's, rewritten
    by smoke_clock.py when the smoke runs it on its origin before the commit."""

    compose = COMPOSE.read_text(encoding="utf-8")
    script = SMOKE.read_text(encoding="utf-8")
    if REWRITE in script and script.index(REWRITE) < script.index(
        'git_q -C "$work/src" commit'
    ):
        compose = _clock().rewrite(compose)
    return _scheduler_command(compose)


def _serve_args(argv: list[str], *extra: str) -> argparse.Namespace:
    assert argv[:4] == ["python", "-m", "worker.cli", "serve"], argv
    parser = argparse.ArgumentParser()
    serve.add_arguments(parser)
    return parser.parse_args(argv[4:] + list(extra))


def _fire_times(args: argparse.Namespace, start: datetime, end: datetime):
    """Each (moment, job) serve's triggers fire at from START to END, real clock."""

    offset = timedelta(0)
    injected = serve._injected(args.now)
    if injected:
        offset = injected - start
    for name, trigger in serve.triggers(args).items():
        shifted = serve.shifted(trigger, offset)
        moment = shifted.get_next_fire_time(None, start)
        while moment is not None and moment < end:
            yield moment, name
            moment = shifted.get_next_fire_time(moment, moment + timedelta(seconds=1))


def test_the_smokes_scheduler_fires_nothing_while_the_smoke_runs(monkeypatch):
    """Started 5 s before any of serve's own triggers in a week, the smoke's scheduler
    fires none of its triggers for QUIET_MINUTES (#1531)."""

    monkeypatch.delenv("STOCK_MONITOR", raising=False)
    quiet = timedelta(minutes=_clock().QUIET_MINUTES)
    argv = smoke_serve_argv()
    args = _serve_args(argv)
    real = _serve_args(["python", "-m", "worker.cli", "serve"])
    starts = sorted(
        {at - EARLY for at, _ in _fire_times(real, WEEK, WEEK + timedelta(days=7))}
    )
    assert len(starts) > 7 * 24 * 2  # the watchdog's two an hour, at least
    collisions = []
    for start in starts:
        for at, name in _fire_times(args, start, start + quiet):
            collisions.append(
                f"started {start:%a %H:%M:%S}: {name} fires {(at - start).seconds} s later"
            )
    assert not collisions, (
        f"deploy_smoke.sh's scheduler ({' '.join(argv)}) fires a trigger within "
        f"{quiet} of its start, and a deploy then finds the lock held (#1531): "
        f"{len(collisions)} such triggers, e.g. {collisions[:3]}. Put it on a quiet clock "
        "(tools/compose/smoke_clock.py QUIET_NOW, run before the origin's commit)."
    )


def test_the_seed_still_keeps_the_catch_up_daily_from_holding_the_lock(
    tmp_path, monkeypatch
):
    """At the quiet clock serve would run a missed daily at start (step 2's test job
    would not get the lock); the smoke's seed of QUIET_DAY's daily stops it (#430)."""

    monkeypatch.delenv("STOCK_MONITOR", raising=False)
    clock = _clock()
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    with sqlite3.connect(data / "stock.db") as conn:
        conn.execute(
            "CREATE TABLE schedule_runs (id INTEGER PRIMARY KEY, job TEXT, "
            "target_date DATE, status TEXT)"
        )
    conn.close()
    runner = serve.Serve(_serve_args(smoke_serve_argv(), "--data-dir", str(data)))
    assert runner.now().date().isoformat() == clock.QUIET_DAY
    assert runner.missed_daily() == "not_complete"
    with sqlite3.connect(data / "stock.db") as conn:
        conn.execute(
            "INSERT INTO schedule_runs (job, target_date, status) "
            "VALUES ('daily', ?, 'success')",
            (clock.QUIET_DAY,),
        )
    conn.close()
    assert runner.missed_daily() is None
    assert SEED_DAY in SMOKE.read_text(encoding="utf-8"), (
        "deploy_smoke.sh's seed does not mark the quiet day's daily done"
    )


def test_the_rewrite_refuses_a_compose_file_without_the_scheduler_command():
    clock = _clock()
    compose = COMPOSE.read_text(encoding="utf-8")
    assert _scheduler_command(clock.rewrite(compose)) == [
        "python",
        "-m",
        "worker.cli",
        "serve",
        "--now",
        clock.QUIET_NOW,
    ]
    with pytest.raises(ValueError, match="smoke_clock.py SERVE, #1531"):
        clock.rewrite(
            compose.replace('"worker.cli", "serve"]', '"worker.cli", "serve", "-v"]')
        )
