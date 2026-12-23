"""The scheduler container's command ``python -m worker.cli serve`` (backend/worker/serve.py, #336).

The schedule and the commands are checked without starting anything. The other
tests run serve in a project tree of its own (test_worker_job.Tree plus copies of
serve.py and the watchdog): a fake ``worker.cli`` routes ``serve`` and ``job`` to
those copies and scripts the steps, so no worker, network or Claude call is
involved; only the docker kill and the 21:30 -> 23:00 scenarios run the real daily
worker, on the verify fixture database with the outside-facing steps faked
(job_daily_child.py).

Like the job, serve runs on Linux only (#333): run these in the image.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import worker.intraday as intraday
import worker.job as job
import worker.notify as notify
import worker.serve as serve
from test_coordinator_scripts import FAKE_GH
from test_worker_job import (
    FAKE_CLI as JOB_FAKE_CLI,
    FIXTURES,
    ON_LINUX,
    Tree,
    _restamp,
    _watchdog,
    end_line,
    skipped_line,
    wait_dead,
)

ROOT = Path(__file__).resolve().parents[2]
TAIPEI = job.TAIPEI
# Free memory is not these tests' subject (the job's tests cover low_memory).
NO_MEMORY_CHECK = (
    "--daily-min-free-memory-gb",
    "0",
    "--news-min-free-memory-gb",
    "0",
    "--us-min-free-memory-gb",
    "0",
)

SERVE_CLI = JOB_FAKE_CLI.replace(
    "\n\nmain()\n",
    r"""

# How long the job waits for HOLDING: far above the 5 s a loaded runner took to get
# there (#870). Past it the limit stays counted from the job's start, so a worker
# stuck before collect fails the test at once instead of hanging the CI job.
HOLDING_WAIT_SECONDS = 60


def limit_from(holding):
    # The job's limit counts from HOLDING, which the worker creates as it waits in
    # collect, its run row written, not from the job's start: a loaded runner can
    # take longer than a test's limit of seconds to get there (#870).
    from worker import job

    step = job._Job.step

    def step_from_holding(self, name, step_args):
        start = self.tree.start

        def start_and_wait(argv, **kwargs):
            process = start(argv, **kwargs)
            give_up = time.monotonic() + HOLDING_WAIT_SECONDS
            while process.poll() is None and not holding.exists():
                if time.monotonic() > give_up:
                    return process
                time.sleep(0.05)
            self.deadline = time.monotonic() + self.limit.total_seconds()
            return process

        self.tree.start = start_and_wait
        return step(self, name, step_args)

    job._Job.step = step_from_holding


def serve_or_real():
    argv = sys.argv[1:]
    holding = os.environ.get("JOB_DAILY_CHILD_HOLDING")
    if holding and argv[:2] == ["job", "daily"]:
        limit_from(Path(holding))
    if argv[:1] == ["serve"]:
        from worker import serve

        parser = argparse.ArgumentParser(prog="worker.cli")
        serve.add_arguments(parser.add_subparsers(dest="command").add_parser("serve"))
        args = parser.parse_args(argv)
        problem = serve.argument_problem(args)
        if problem:
            parser.error(problem)
        sys.exit(serve.run(args))
    real = os.environ.get("FAKE_REAL_DAILY")
    if real and argv[:1] == ["daily"]:
        # The real worker in this same process: PR_SET_PDEATHSIG survives exec.
        env = {**os.environ, "PYTHONPATH": os.environ["FAKE_REAL_BACKEND"]}
        os.execve(sys.executable, [sys.executable, "-X", "utf8", real, *argv], env)


serve_or_real()
main()
""",
)
assert SERVE_CLI != JOB_FAKE_CLI


# The event monitor and what it sources or runs (#338).
MONITOR_SCRIPTS = (
    "monitor.sh",
    # #1433: the workflow settings coordinator_lib.sh and coordinator_json.py read
    "workflow.json",
    "workflow_config.sh",
    "workflow_config.py",
    "event_queue.py",
    # #1460: the event source workflow.json names, as in the image
    "stock_lab_events.py",
    "coordinator_lib.sh",
    "coordinator_json.py",
    "gh_auth.sh",
    "orca_wake.sh",
    "http_wake.sh",
    "http_orca.sh",
)


class ServeTree(Tree):
    def __init__(self, root: Path) -> None:
        super().__init__(root)
        worker = self.backend / "worker"
        # serve reads the notify, preopen, premarket-ai and intraday logs through
        # worker.notify (#728), worker.preopen (#755), worker.premarket_ai (#1041) and
        # worker.intraday (#801, which imports worker.fugle); all standard library only
        # at the top.
        for name in (
            "serve.py",
            "notify.py",
            "preopen.py",
            "premarket_ai.py",
            # ai-list (#1145) reads its log through worker.ai_list, which takes
            # premarket-ai's clock.
            "ai_list.py",
            # ai-short (#1231) reads its log through worker.ai_short (ai_list's run).
            "ai_short.py",
            "intraday.py",
            "fugle.py",
            # perf-rollup (#1668): serve reads its time limit; standard library and job only at the top.
            "perf_rollup.py",
        ):
            shutil.copyfile(ROOT / "backend" / "worker" / name, worker / name)
        (worker / "cli.py").write_text(SERVE_CLI, encoding="utf-8")
        ops = self.project / "tools" / "ops"
        ops.mkdir(parents=True)
        for name in MONITOR_SCRIPTS + ("watchdog.sh", "watchdog_helper.py"):
            shutil.copyfile(ROOT / "tools" / "ops" / name, ops / name)

    def start_serve(self, *args: str, extra_env=None, **fake) -> subprocess.Popen:
        return subprocess.Popen(
            [
                sys.executable,
                "-m",
                "worker.cli",
                "serve",
                "--data-dir",
                str(self.data),
                *NO_MEMORY_CHECK,
                *args,
            ],
            cwd=self.backend,
            env=self.environment(
                {"PYTHONFAULTHANDLER": "1", **(extra_env or {})}, **fake
            ),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )


class Output:
    """The lines a serve process prints (its jobs share its stdout)."""

    def __init__(self, process: subprocess.Popen) -> None:
        self.lines: list[str] = []
        self._changed = threading.Condition()
        threading.Thread(target=self._read, args=(process.stdout,), daemon=True).start()

    def _read(self, stream) -> None:
        for line in stream:
            with self._changed:
                self.lines.append(line.rstrip("\n"))
                self._changed.notify_all()

    def wait_for(self, pattern: str, timeout: float = 90) -> str:
        regex = re.compile(pattern)
        deadline = time.monotonic() + timeout
        with self._changed:
            while True:
                found = next((line for line in self.lines if regex.search(line)), None)
                if found is not None:
                    return found
                left = deadline - time.monotonic()
                if left <= 0:
                    raise AssertionError(
                        f"no line matching {pattern!r} within {timeout} s:\n"
                        + "\n".join(self.lines)
                    )
                self._changed.wait(left)


@pytest.fixture
def serve_tree(tmp_path) -> ServeTree:
    if not ON_LINUX:
        pytest.skip("worker.serve runs on Linux only (#333)")
    return ServeTree(tmp_path)


def serve_args(*argv: str) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    serve.add_arguments(parser)
    return parser.parse_args(list(argv))


def in_tree(tree: ServeTree, monkeypatch, **fake) -> None:
    """Run serve in this process against TREE: its commands start the tree's job."""

    monkeypatch.setattr(serve, "ROOT", tree.project)
    for name in ("STOCK_CLAUDE_CLI", "PYTHONPATH"):
        monkeypatch.delenv(name, raising=False)
    for name, value in tree.environment(**fake).items():
        if os.environ.get(name) != value:
            monkeypatch.setenv(name, value)


def stop(process: subprocess.Popen, out: Output | None = None) -> int:
    process.send_signal(signal.SIGTERM)
    try:
        return process.wait(timeout=60)
    except subprocess.TimeoutExpired:
        pass
    # Still running (#503): SIGABRT makes faulthandler (PYTHONFAULTHANDLER, set by
    # start_serve) print every thread's stack to the output before the process dies.
    process.send_signal(signal.SIGABRT)
    try:
        process.wait(timeout=30)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=30)
    lines = out.lines if out is not None else []
    if out is None and process.stdout is not None:
        lines = process.stdout.read().splitlines()
    time.sleep(0.5)  # the reader thread takes the last lines
    raise AssertionError(
        "serve did not stop within 60 s of SIGTERM; its output and stacks:\n"
        + "\n".join(lines)
    )


# The schedule (docs/ops/platform/windows.md: the Task Scheduler triggers) -----------------------


def fire_times(trigger, start: datetime, end: datetime) -> list[datetime]:
    times, previous, now = [], None, start
    while True:
        moment = trigger.get_next_fire_time(previous, now)
        if moment is None or moment >= end:
            return times
        times.append(moment.astimezone(TAIPEI))
        previous = now = moment


def test_the_triggers_fire_at_the_schedule_times():
    triggers = serve.triggers(serve_args())
    monday = datetime(2026, 10, 19, tzinfo=TAIPEI)
    week = (monday, monday + timedelta(days=7))
    daily = fire_times(triggers["daily"], *week)
    # #466: 21:30, with 23:00 as the retry (or the institutional refetch); no 18:30.
    assert [moment.strftime("%a %H:%M") for moment in daily] == [
        f"{day} {hm}"
        for day in ("Mon", "Tue", "Wed", "Thu", "Fri")
        for hm in ("21:30", "23:00")
    ]
    news = fire_times(triggers["news"], *week)
    assert news == [monday + timedelta(hours=2 * index) for index in range(84)]
    watchdog = fire_times(triggers["watchdog"], *week)
    assert watchdog == [
        monday + timedelta(minutes=15 + 30 * index) for index in range(7 * 48)
    ]


def test_the_triggers_follow_the_options():
    triggers = serve.triggers(
        serve_args(
            "--daily-times",
            "17:05",
            "--news-interval-hours",
            "3",
            "--watchdog-minutes",
            "0",
        )
    )
    friday = datetime(2026, 10, 23, tzinfo=TAIPEI)
    day = (friday, friday + timedelta(days=1))
    assert [t.strftime("%H:%M") for t in fire_times(triggers["daily"], *day)] == [
        "17:05"
    ]
    assert [t.hour for t in fire_times(triggers["news"], *day)] == list(range(0, 24, 3))
    assert len(fire_times(triggers["watchdog"], *day)) == 24


@pytest.mark.parametrize("hours", range(1, serve.NEWS_INTERVAL_MAX_HOURS + 1))
def test_every_allowed_news_interval_makes_a_job(tmp_path, hours):
    """#368: 24 used to pass the argument check and then crash on APScheduler's */24."""

    args = serve_args(
        "--data-dir", str(tmp_path / "data"), "--news-interval-hours", str(hours)
    )
    assert serve.argument_problem(args) is None
    runner = serve.Serve(args)
    assert {scheduled.id for scheduled in runner.scheduler().get_jobs()} == {
        "daily",
        "news",
        "us",
        "adr",
        "night",
        "preopen",
        "premarket-ai",
        "ai-list",
        "ai-short",
        "notify",
        "intraday",
        "statements",
        "perf-rollup",
        "watchdog",
        # #468: serve's own read of the maintenance marker, not a job it starts.
        "maintenance-watch",
    }
    assert all(moment is not None for moment in runner.next_times().values())
    friday = datetime(2026, 10, 23, tzinfo=TAIPEI)
    news = fire_times(serve.triggers(args)["news"], friday, friday + timedelta(days=1))
    assert [moment.hour for moment in news] == list(range(0, 24, hours))
    assert {moment.minute for moment in news} == {0}


def test_a_news_interval_starts_again_at_midnight_every_day():
    midnight = datetime(2026, 10, 23, tzinfo=TAIPEI)

    def news(hours: int, days: int) -> list[datetime]:
        trigger = serve.triggers(serve_args("--news-interval-hours", str(hours)))[
            "news"
        ]
        return fire_times(trigger, midnight, midnight + timedelta(days=days))

    # 5 does not divide the day: the last run of a day is 4 hours before the next.
    assert [moment.strftime("%d %H") for moment in news(5, 2)] == [
        f"{day} {hour:02d}" for day in (23, 24) for hour in (0, 5, 10, 15, 20)
    ]
    # A whole day is one run, at 0:00.
    assert news(24, 3) == [midnight + timedelta(days=index) for index in range(3)]


def test_an_injected_clock_moves_the_triggers():
    real = datetime(2026, 10, 29, 3, 0, tzinfo=timezone.utc)
    injected = datetime(2026, 10, 19, 21, 29, 50, tzinfo=TAIPEI)
    offset = injected - real
    daily = serve.triggers(serve_args())["daily"]
    moved = serve.shifted(daily, offset)
    # 10 seconds after the real now, the scheduler's clock reaches 21:30.
    first = moved.get_next_fire_time(None, real)
    assert first == real + timedelta(seconds=10)
    second = moved.get_next_fire_time(first, first)
    assert (second + offset).astimezone(TAIPEI) == datetime(
        2026, 10, 19, 23, 0, tzinfo=TAIPEI
    )
    assert serve.shifted(daily, timedelta(0)) is daily


# The commands (docs/ops/platform/windows.md: what Task Scheduler ran) ---------------------------


def test_the_commands_are_the_ones_task_scheduler_ran(tmp_path, monkeypatch):
    monkeypatch.setenv(job.JOB_LOCK_ENV, "/inherited/daily.lock")
    data = tmp_path / "data"
    runner = serve.Serve(
        serve_args("--data-dir", str(data), "--claude-cli", "/usr/local/bin/claude")
    )
    at = runner.now()
    python = [sys.executable, "-X", "utf8", "-m", "worker.cli", "job"]
    common = ["--trigger", "scheduler", "--data-dir", str(data)]
    common += ["--log-dir", str(data / "logs")]
    daily, environment = runner.command("daily", at)
    assert daily == [
        *python,
        "daily",
        *common,
        "--min-free-memory-gb",
        "2",
        "--claude-cli",
        "/usr/local/bin/claude",
        # #466: a scheduled daily ends before the next trigger.
        "--time-limit-minutes",
        "80",
    ]
    assert environment["STOCK_DATA_DIR"] == str(data)
    assert environment["STOCK_DB_PATH"] == str(data / "stock.db")
    assert environment["PYTHONPATH"] == str(ROOT / "backend")
    # Only the job holding the lock tells its worker; serve holds none.
    assert job.JOB_LOCK_ENV not in environment
    assert "WATCHDOG_NOW" not in environment
    news, _ = runner.command("news", at)
    assert news == [
        *python,
        "news",
        *common,
        "--min-free-memory-gb",
        "1",
        "--claude-cli",
        "/usr/local/bin/claude",
    ]
    watchdog, _ = runner.command("watchdog", at)
    assert Path(watchdog[0]).stem.lower() == "bash"
    assert watchdog[1:] == [
        str(ROOT / "tools" / "ops" / "watchdog.sh"),
        "--data-dir",
        str(data),
        "--python",
        sys.executable,
    ]
    switched = serve.Serve(
        serve_args(
            "--data-dir",
            str(data),
            "--skip-news-llm",
            "--watchdog-dry-run",
            "--daily-time-limit-minutes",
            "0.5",
            "--news-time-limit-minutes",
            "3",
        )
    )
    assert switched.command("news", at)[0][-3:] == [
        "--skip-news-llm",
        "--time-limit-minutes",
        "3",
    ]
    assert switched.command("daily", at)[0][-2:] == ["--time-limit-minutes", "0.5"]
    assert switched.command("watchdog", at)[0][-1] == "--dry-run"


def test_an_injected_clock_reaches_the_daily_target_and_the_watchdog(tmp_path):
    runner = serve.Serve(
        serve_args("--data-dir", str(tmp_path), "--now", "2026-10-19T21:29:50")
    )
    at = runner.now()
    assert abs(at - datetime(2026, 10, 19, 21, 29, 50, tzinfo=TAIPEI)) < timedelta(
        seconds=30
    )
    assert runner.command("daily", at)[0][-2:] == ["--date", "2026-10-19"]
    assert "--date" not in runner.command("news", at)[0]
    _, environment = runner.command("watchdog", at)
    assert environment["WATCHDOG_NOW"] == str(int(at.timestamp()))


def test_the_backstop_is_five_minutes_past_the_job_limit(tmp_path):
    # #466 review: 5, not 10, so a scheduled daily's backstop (22:55) is before 23:00.
    runner = serve.Serve(serve_args("--data-dir", str(tmp_path)))
    assert runner.backstop("daily") == 85 * 60
    assert runner.backstop("news") == 95 * 60
    assert runner.backstop("watchdog") == 10 * 60
    short = serve.Serve(
        serve_args("--data-dir", str(tmp_path), "--daily-time-limit-minutes", "1")
    )
    assert short.backstop("daily") == 6 * 60


def test_a_stuck_scheduled_daily_is_killed_before_the_next_trigger(tmp_path):
    """#466: 23:00 is 90 minutes after 21:30, inside the job's own 150-minute limit.

    A 21:30 run that hangs must end before 23:00: otherwise 23:00 finds the lock
    held, records already_running and the day is not retried. The job ends it at
    its limit (22:50, decision 6638008818); serve's backstop (22:55, review
    6641540634) ends a job that does not end itself, still before 23:00.
    """

    runner = serve.Serve(serve_args("--data-dir", str(tmp_path)))
    times = serve._daily_times(serve.DAILY_TIMES)
    gaps = [
        (later[0] - earlier[0]) * 60 + later[1] - earlier[1]
        for earlier, later in zip(times, times[1:])
    ]
    assert gaps == [90]
    limit = runner.args.daily_time_limit_minutes
    assert limit == 80 and limit < min(gaps)
    assert runner.backstop("daily") < min(gaps) * 60
    # A manual `job daily` keeps the job's own limit (long catch-up runs).
    assert job.TIME_LIMIT_MINUTES["daily"] == 150


def test_the_monitor_polls_every_minute_only_when_switched_on(monkeypatch):
    assert "monitor" not in serve.triggers(serve_args())
    friday = datetime(2026, 10, 23, tzinfo=TAIPEI)
    for mode in ("on", "record-only"):
        monitor = serve.triggers(serve_args("--monitor", mode))["monitor"]
        polls = fire_times(monitor, friday, friday + timedelta(days=1))
        assert polls == [friday + timedelta(minutes=m) for m in range(24 * 60)]
    # Compose sets STOCK_MONITOR (docker-compose.yml); an empty value is off.
    monkeypatch.setenv("STOCK_MONITOR", "on")
    assert serve_args().monitor == "on"
    monkeypatch.setenv("STOCK_MONITOR", "")
    assert serve_args().monitor == "off"
    monkeypatch.setenv("STOCK_MONITOR", "yes")
    assert "STOCK_MONITOR" in serve.argument_problem(serve_args())


def test_the_monitor_command_is_one_poll_of_monitor_sh(tmp_path):
    data = tmp_path / "data"
    runner = serve.Serve(serve_args("--data-dir", str(data), "--monitor", "on"))
    at = runner.now()
    monitor, environment = runner.command("monitor", at)
    assert Path(monitor[0]).stem.lower() == "bash"
    assert monitor[1:] == [
        str(ROOT / "tools" / "ops" / "monitor.sh"),
        "--once",
        "--data-dir",
        str(data),
        "--queue-dir",
        "/coordination",
        "--python",
        sys.executable,
        # Orca is on the Windows host: both go through its wake listener (B3).
        "--orca",
        str(ROOT / "tools" / "ops" / "http_orca.sh"),
        "--waker",
        str(ROOT / "tools" / "ops" / "http_wake.sh"),
    ]
    assert "MONITOR_NOW" not in environment
    # The watchdog reads the monitor's heartbeat where the monitor writes it.
    watchdog, _ = runner.command("watchdog", at)
    assert watchdog[-2:] == ["--monitor-dir", "/coordination"]
    assert (
        "--monitor-dir"
        not in serve.Serve(serve_args("--data-dir", str(data))).command("watchdog", at)[
            0
        ]
    )
    assert runner.backstop("monitor") == 10 * 60
    other = serve.Serve(
        serve_args(
            "--data-dir",
            str(data),
            "--monitor",
            "record-only",
            "--monitor-dir",
            str(tmp_path / "queue"),
            "--monitor-waker",
            "/app/tools/ops/orca_wake.sh",
            "--monitor-orca",
            "orca",
            "--now",
            "2026-10-25T20:01:57",
        )
    )
    at = other.now()
    monitor, environment = other.command("monitor", at)
    assert monitor[5:7] == ["--queue-dir", str(tmp_path / "queue")]
    assert monitor[-5:] == [
        "--orca",
        "orca",
        "--waker",
        "/app/tools/ops/orca_wake.sh",
        "--record-only",
    ]
    assert environment["MONITOR_NOW"] == str(int(at.timestamp()))


@pytest.mark.parametrize(
    "argv, message",
    [
        (["--daily-times", "25:00"], "not a time of day"),
        (["--daily-times", "18"], "not HH:MM"),
        (
            ["--news-interval-hours", "0"],
            "--news-interval-hours must be between 1 and 24",
        ),
        (
            ["--news-interval-hours", "25"],
            "--news-interval-hours must be between 1 and 24",
        ),
        (
            ["--news-interval-hours", "-1"],
            "--news-interval-hours must be between 1 and 24",
        ),
        (["--daily-time-limit-minutes", "0"], "--daily-time-limit-minutes"),
        (["--us-times", "6:3x"], "--us-times: not HH:MM"),
        (["--us-time-limit-minutes", "0"], "--us-time-limit-minutes"),
        (["--us-min-free-memory-gb", "-1"], "--us-min-free-memory-gb"),
        (["--news-min-free-memory-gb", "-1"], "--news-min-free-memory-gb"),
        (["--now", "yesterday"], "isoformat"),
    ],
)
def test_bad_arguments_are_refused(argv, message):
    assert message in serve.argument_problem(serve_args(*argv))


@pytest.mark.parametrize("hours", ["0", "25"])
def test_the_cli_refuses_a_news_interval_outside_the_range_with_exit_2(tmp_path, hours):
    """The real worker.cli: the argument check ends the process before any scheduling."""

    names = ("STOCK_DATA_DIR", "STOCK_DB_PATH", "STOCK_RAW_DIR")
    completed = subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            "-m",
            "worker.cli",
            "serve",
            "--data-dir",
            str(tmp_path / "data"),
            "--news-interval-hours",
            hours,
        ],
        cwd=ROOT / "backend",
        env={key: value for key, value in os.environ.items() if key not in names},
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert completed.returncode == 2, completed.stdout + completed.stderr
    assert "--news-interval-hours must be between 1 and 24" in completed.stderr
    assert "serve ready" not in completed.stdout


@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_serve_refuses_to_start_off_linux(tmp_path, monkeypatch, capsys, platform):
    monkeypatch.setattr(job.sys, "platform", platform)
    data = tmp_path / "serve-data"
    assert serve.run(serve_args("--data-dir", str(data))) == job.PLATFORM_EXIT
    assert (
        f"worker.serve runs on Linux only (the backend image, #333), not {platform}"
        in capsys.readouterr().err
    )
    assert not data.exists()


# Time limits (AC-3) ------------------------------------------------------------------


@pytest.mark.parametrize("name", ["daily", "news"])
def test_a_job_started_by_serve_ends_at_its_time_limit(
    serve_tree, monkeypatch, capsys, name
):
    in_tree(serve_tree, monkeypatch, **{f"{name}_sleep": 120})
    runner = serve.Serve(
        serve_args(
            "--data-dir",
            str(serve_tree.data),
            *NO_MEMORY_CHECK,
            f"--{name}-time-limit-minutes",
            "0.05",
        )
    )
    started = time.monotonic()
    assert runner.fire(name) == job.TIMEOUT_EXIT
    assert time.monotonic() - started < 60
    log = serve_tree.log(name)
    prefix = "news " if name == "news" else ""
    assert (
        f"--- {prefix}timeout: killed at the 0.05 minute limit of the {name} job"
        f" (exit={job.TIMEOUT_EXIT})" in log
    )
    expected = (str(job.TIMEOUT_EXIT), "timeout" if name == "news" else "")
    assert [groups[1:] for groups in end_line(log)] == [expected]
    if name == "news":
        assert "--- news-llm timeout: not started" in log
    assert wait_dead(serve_tree.calls()[0]["pid"])
    assert re.search(
        rf" serve end job={name} pid=\d+ exit={job.TIMEOUT_EXIT} seconds=\d+$",
        capsys.readouterr().out,
        re.MULTILINE,
    )


def test_a_run_past_the_backstop_is_killed_with_its_worker(
    serve_tree, monkeypatch, capsys
):
    in_tree(serve_tree, monkeypatch, daily_sleep=120)
    monkeypatch.setattr(serve.Serve, "backstop", lambda self, name: 2.0)
    runner = serve.Serve(
        serve_args("--data-dir", str(serve_tree.data), *NO_MEMORY_CHECK)
    )
    assert runner.fire("daily") is None
    out = capsys.readouterr().out
    assert re.search(
        r" serve killed job=daily pid=\d+ reason=still_running_after_", out
    )
    assert re.search(r" serve end job=daily pid=\d+ exit=killed ", out)
    assert wait_dead(serve_tree.calls()[0]["pid"]), "the worker outlived its job"
    # Killed: the log has a start line and no end line, and the lock is free.
    assert end_line(serve_tree.log("daily")) == []
    lock = job.FileLock(job.lock_path(serve_tree.data, "daily"))
    assert lock.acquire()
    lock.release()


# One job of a kind at a time (AC-5) --------------------------------------------------


def test_an_overlapping_daily_trigger_records_already_running(serve_tree, monkeypatch):
    from apscheduler.triggers.interval import IntervalTrigger

    release = serve_tree.root / "release"
    in_tree(serve_tree, monkeypatch, daily_until=release, daily_sleep=90)
    # The real scheduler set-up, with daily due every second.
    monkeypatch.setattr(
        serve,
        "triggers",
        lambda args: {"daily": IntervalTrigger(seconds=1, timezone=TAIPEI)},
    )
    runner = serve.Serve(
        serve_args("--data-dir", str(serve_tree.data), *NO_MEMORY_CHECK)
    )
    scheduler = runner.scheduler()
    thread = threading.Thread(target=scheduler.start, daemon=True)
    thread.start()
    try:
        first = serve_tree.wait_for_call(1)
        second = serve_tree.wait_for_call(2)
    finally:
        release.touch()
        scheduler.shutdown(wait=True)
        thread.join(timeout=60)
    assert first["argv"] == ["daily", "--trigger", "scheduler"]
    assert second["argv"] == [
        "daily",
        "--trigger",
        "scheduler",
        "--skip-reason",
        "already_running",
    ]
    # The second job's worker started while the first still ran.
    assert wait_dead(first["pid"])
    skipped = skipped_line(serve_tree.log("daily"))
    assert skipped.group(1) == "already_running"
    assert skipped.group(2) == f"lock={job.lock_path(serve_tree.data, 'daily')}"


# The watchdog (AC-2) ------------------------------------------------------------------


@pytest.mark.parametrize("daily_ended", [True, False], ids=["daily-ended", "daily-cut"])
def test_the_watchdog_started_by_serve_decides_as_watchdog_sh(
    serve_tree, tmp_path, daily_ended
):
    # Monday 2026-10-19: the watchdog at 23:15 Taipei reads the Windows wrapper's
    # logs (fixtures, test_worker_job), written from 22:15 on.
    fire = datetime(2026, 10, 19, 23, 15, tzinfo=TAIPEI)
    first = fire.timestamp() - 3600
    day = "20261019"
    datas = [serve_tree.data, tmp_path / "direct"]
    for data in datas:
        logs = data / "logs"
        logs.mkdir(parents=True)
        daily = _restamp(
            (FIXTURES / "wrapper_daily.txt").read_text(encoding="utf-8"), first
        )
        if not daily_ended:
            daily = daily.splitlines(keepends=True)[0]
        (logs / f"daily-{day}.log").write_text(daily, encoding="utf-8")
        news = logs / f"news-{day}.log"
        news.write_text(
            _restamp(
                (FIXTURES / "wrapper_news.txt").read_text(encoding="utf-8"), first
            ),
            encoding="utf-8",
        )
        os.utime(news, (fire.timestamp() - 600,) * 2)
    process = serve_tree.start_serve(
        "--now", (fire - timedelta(seconds=3)).isoformat(), "--watchdog-dry-run"
    )
    out = Output(process)
    try:
        out.wait_for(r" serve end job=watchdog pid=\d+ exit=0 ")
    finally:
        assert stop(process) == 0
    out.wait_for(r" serve stopped$")
    # The moment the watchdog judged: WATCHDOG_NOW, the first stamp of its log.
    stamp = (serve_tree.data / "logs" / "watchdog.log").read_text().split()[0]
    now = int(
        datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ")
        .replace(tzinfo=timezone.utc)
        .timestamp()
    )
    assert 0 <= now - fire.timestamp() < 30
    by_serve = [
        line.replace(serve_tree.data.as_posix(), "<data>")
        for line in out.lines
        if " serve " not in line
    ]
    assert by_serve == _watchdog(datas[1], now)
    keys = re.findall(r" anomaly_planned key=(\S+)", "\n".join(by_serve))
    assert keys == (
        ["news_llm_failed"] if daily_ended else ["daily_no_end", "news_llm_failed"]
    )


# docker kill (AC-4, #224) and docker stop --------------------------------------------


def _rows(db: Path) -> list[tuple]:
    with sqlite3.connect(db) as conn:
        return conn.execute(
            "SELECT id, status, error, host, pid, summary_json FROM schedule_runs"
            " WHERE target_date = '2026-10-16' ORDER BY id"
        ).fetchall()


def _wait_for_running_row(db: Path, timeout: float = 120) -> tuple:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        running = [row for row in _rows(db) if row[1] == "running"]
        if running:
            return running[0]
        time.sleep(0.1)
    raise AssertionError(f"no running row within {timeout} s: {_rows(db)}")


def test_a_killed_serve_leaves_no_lock_and_the_next_daily_closes_its_run_at_once(
    serve_tree,
):
    tree = serve_tree
    built = subprocess.run(
        [
            sys.executable,
            str(ROOT / "tools" / "verify" / "fixture_db.py"),
            "--dest",
            str(tree.data),
        ],
        capture_output=True,
        text=True,
        timeout=600,
    )
    assert built.returncode == 0, built.stderr
    db = tree.data / "stock.db"
    real = {
        "FAKE_REAL_DAILY": str(Path(__file__).with_name("job_daily_child.py")),
        "FAKE_REAL_BACKEND": str(ROOT / "backend"),
    }
    # The us job's first time after both clocks: no us catch-up (#568) joins the daily.
    claude = ("--claude-cli", str(tree.root / "no-claude"), "--us-times", "23:59")
    # Friday 2026-10-16 21:30 on the injected clock; collect then waits for a file
    # that never comes, so the run row stays running.
    killed = tree.start_serve(
        "--now",
        "2026-10-16T21:29:58",
        *claude,
        extra_env={**real, "JOB_DAILY_CHILD_HOLD": str(tree.root / "never")},
    )
    out = Output(killed)
    try:
        row_id, _, _, host, worker_pid, _ = _wait_for_running_row(db)
    except BaseException:
        killed.kill()
        raise
    os.kill(killed.pid, signal.SIGKILL)  # docker kill: SIGKILL to the whole container
    killed.wait(timeout=30)
    (job_pid,) = tree.job_pids()
    assert wait_dead(job_pid) and wait_dead(worker_pid), "a job outlived serve"
    assert not [line for line in out.lines if " serve end " in line]
    lock_file = job.lock_path(tree.data, "daily")
    lock = job.FileLock(lock_file)
    assert lock.acquire(), "the killed run left its lock held"
    lock.release()
    # The new container: another hostname, and its PIDs start over, so the
    # killed worker's PID may belong to a live process (this test's own).
    with sqlite3.connect(db) as conn:
        conn.execute(
            "UPDATE schedule_runs SET host = '0123456789ab', pid = ? WHERE id = ?",
            (os.getpid(), row_id),
        )
    started = time.monotonic()
    # 22:10, between the two triggers and off the news hours: the restarted serve
    # runs the day's daily at once, as its 21:30 run did not complete (#342,
    # decision 5).
    restarted = tree.start_serve(
        "--now", "2026-10-16T22:10:00", *claude, extra_env=real
    )
    out = Output(restarted)
    try:
        out.wait_for(r" serve catchup job=daily reason=not_complete$", timeout=60)
        end = out.wait_for(r" serve end job=daily ", timeout=300)
    finally:
        assert stop(restarted) == 0
    assert time.monotonic() - started < 300
    assert " exit=0 " in end, "\n".join(out.lines)
    old, new = [row for row in _rows(db) if row[0] >= row_id]
    assert old[1] == "failed"
    assert old[2] == (
        f"abandoned: process {os.getpid()} on 0123456789ab no longer holds {lock_file}"
    )
    assert new[1] == "success" and new[3] == host
    assert json.loads(new[5])["runtime"]["job_lock"] == str(lock_file)
    log = tree.log("daily")
    assert log.count(" start job=daily trigger=scheduler date=2026-10-16") == 2
    assert [groups[1:] for groups in end_line(log)] == [("0", "")]


def _fire_scheduled_daily(tree: ServeTree, at: str, *options: str) -> list[str]:
    """Run the real scheduler from AT (Taipei) until its daily trigger has run once.

    The start-up catch-up is dropped: this is the serve that has been running all
    evening, so 23:00 is its trigger, not a restart. Returns serve's lines.
    """

    from apscheduler.events import EVENT_JOB_ERROR, EVENT_JOB_EXECUTED

    runner = serve.Serve(
        serve_args(
            "--data-dir",
            str(tree.data),
            *NO_MEMORY_CHECK,
            "--claude-cli",
            str(tree.root / "no-claude"),
            "--now",
            at,
            *options,
        )
    )
    upcoming = runner.next_times()["daily"]
    assert upcoming is not None and upcoming - runner.now() < timedelta(seconds=30), (
        f"the next daily from {at} is at {upcoming}"
    )
    scheduler = runner.scheduler()
    if scheduler.get_job("daily-catchup"):
        scheduler.remove_job("daily-catchup")
    done = threading.Event()
    scheduler.add_listener(
        lambda event: event.job_id == "daily" and done.set(),
        EVENT_JOB_EXECUTED | EVENT_JOB_ERROR,
    )
    thread = threading.Thread(target=scheduler.start, daemon=True)
    thread.start()
    try:
        assert done.wait(timeout=300), f"no daily trigger from {at} within 300 s"
    finally:
        scheduler.shutdown(wait=True)
        thread.join(timeout=60)
    return [line for line in tree.log("daily").splitlines() if " start job=" in line]


@pytest.mark.parametrize("first", ["success", "partial", "stuck"])
def test_what_the_2300_trigger_runs_after_the_2130_run(serve_tree, monkeypatch, first):
    """#466 AC-1: 23:00 after 21:30, on the verify fixture database.

    21:30 success: 23:00 is a skipped already_complete row whose only step is the
    institutional refetch (#396; faked here, no request). 21:30 partial (the margin
    file not out yet, say): 23:00 is a full daily of the same date again. 21:30
    stuck (decision 6638008818): the job ends it at its limit (80 minutes, 22:50;
    3 seconds here, from when collect waits), and 23:00 takes the lock, records the row abandoned and runs
    the day again.
    """

    tree = serve_tree
    built = subprocess.run(
        [
            sys.executable,
            str(ROOT / "tools" / "verify" / "fixture_db.py"),
            "--dest",
            str(tree.data),
        ],
        capture_output=True,
        text=True,
        timeout=600,
    )
    assert built.returncode == 0, built.stderr
    db = tree.data / "stock.db"
    with sqlite3.connect(db) as conn:
        before = conn.execute(
            "SELECT coalesce(max(id), 0) FROM schedule_runs"
        ).fetchone()[0]
    conn.close()
    in_tree(
        tree,
        monkeypatch,
        real_daily=Path(__file__).with_name("job_daily_child.py"),
        real_backend=ROOT / "backend",
    )
    partial = tree.root / "collect-partial"
    if first == "partial":
        partial.touch()
    monkeypatch.setenv("JOB_DAILY_CHILD_COLLECT_PARTIAL", str(partial))
    options = ()
    holding = tree.root / "holding"
    if first == "stuck":
        # collect waits for a file that never comes. The 3 seconds count from
        # when it starts waiting, its run row written (#870).
        monkeypatch.setenv("JOB_DAILY_CHILD_HOLD", str(tree.root / "never"))
        monkeypatch.setenv("JOB_DAILY_CHILD_HOLDING", str(holding))
        options = ("--daily-time-limit-minutes", "0.05")
    # Friday 2026-10-16 on the injected clock.
    _fire_scheduled_daily(tree, "2026-10-16T21:29:58", *options)
    partial.unlink(missing_ok=True)
    monkeypatch.delenv("JOB_DAILY_CHILD_HOLD", raising=False)
    monkeypatch.delenv("JOB_DAILY_CHILD_HOLDING", raising=False)
    assert holding.exists() == (first == "stuck")
    if first == "stuck":
        log = tree.log("daily")
        assert "timeout: killed at the 0.05 minute limit of the daily job" in log
    starts = _fire_scheduled_daily(tree, "2026-10-16T22:59:58")
    assert len(starts) == 2
    assert all(" trigger=scheduler date=2026-10-16 " in line for line in starts)
    with sqlite3.connect(db) as conn:
        rows = conn.execute(
            "SELECT id, status, summary_json, error FROM schedule_runs"
            " WHERE job = 'daily' AND id > ? ORDER BY id",
            (before,),
        ).fetchall()
        steps = {
            run_id: [
                step
                for (step,) in conn.execute(
                    "SELECT step FROM schedule_run_steps WHERE schedule_run_id = ?"
                    " ORDER BY id",
                    (run_id,),
                )
            ]
            for run_id, _, _, _ in rows
        }
    conn.close()
    (first_id, first_status, _, first_error), (second_id, second_status, raw, _) = rows
    second = json.loads(raw)
    assert "collect" in steps[first_id]
    if first == "stuck":
        lock_file = job.lock_path(tree.data, "daily")
        assert first_status == "failed"
        assert first_error.startswith("abandoned: process ")
        assert first_error.endswith(f" no longer holds {lock_file}")
    else:
        assert first_status == first
    if first == "success":
        assert second_status == "skipped"
        assert second["reason"] == "already_complete"
        assert second["related_run_id"] == first_id
        assert steps[second_id] == ["institutional_refetch"]
        assert second["institutional_refetch"]["status"] == "success"
    else:
        assert second_status == "success"
        assert "collect" in steps[second_id] and "analyze" in steps[second_id]
        assert "institutional_refetch" not in steps[second_id]


def test_a_stopped_serve_ends_its_jobs(serve_tree):
    process = serve_tree.start_serve("--now", "2026-10-19T21:29:58", daily_sleep=120)
    out = Output(process)
    worker = serve_tree.wait_for_call(1)
    assert stop(process) == 0  # docker stop: SIGTERM to serve (tini forwards it)
    out.wait_for(r" serve stopping signal=SIGTERM$")
    out.wait_for(r" serve stop_kill pid=\d+$")
    out.wait_for(r" serve stopped$")
    assert wait_dead(worker["pid"]), "the worker outlived serve"
    lock = job.FileLock(job.lock_path(serve_tree.data, "daily"))
    assert lock.acquire()
    lock.release()


# The event monitor (#338) ------------------------------------------------------------


def test_a_restarted_serve_does_not_wake_again_for_the_events_it_queued(
    serve_tree, tmp_path
):
    """AC-1: serve's monitor job wakes once for an event; the scheduler container
    restarted (serve stopped and started again) polls the same answers and does not."""
    fake, bin_dir, queue = tmp_path / "fake", tmp_path / "bin", tmp_path / "queue"
    for directory in (fake, bin_dir, queue):
        directory.mkdir()
    gh = bin_dir / "gh"
    gh.write_text(FAKE_GH, encoding="utf-8", newline="\n")
    gh.chmod(0o755)
    # A green CI result wakes at once; a new PR alone waits for the next wake (#711).
    green = {
        "name": "required",
        "workflowName": "CI",
        "status": "COMPLETED",
        "conclusion": "SUCCESS",
        "detailsUrl": "https://github.com/x/actions/runs/1/job/10",
    }
    (fake / "gh_pr_list.json").write_text(
        json.dumps(
            [
                {
                    "number": 7,
                    "title": "t",
                    "url": "u",
                    "headRefOid": "c" * 40,
                    "statusCheckRollup": [green],
                }
            ]
        ),
        encoding="utf-8",
    )
    (queue / "coordinator-heartbeat.json").write_text(
        json.dumps(
            {
                "session_id": "coord",
                "terminal_handle": "term_coord",
                "written_at": "2026-10-25T11:55:00Z",
            }
        ),
        encoding="utf-8",
    )
    waker = tmp_path / "waker.sh"
    waker.write_text(
        f'printf "%s\\n" "$1" >>"{fake / "woken.log"}"\n',
        encoding="utf-8",
        newline="\n",
    )
    env = {"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "FAKE_DIR": str(fake)}
    args = (
        "--monitor",
        "on",
        "--monitor-dir",
        str(queue),
        "--monitor-waker",
        str(waker),
    )
    # 20:02 and 20:03 Taipei: no other job fires then.
    for at in ("2026-10-25T20:01:57", "2026-10-25T20:02:57"):
        process = serve_tree.start_serve(*args, "--now", at, extra_env=env)
        out = Output(process)
        try:
            end = out.wait_for(r" serve end job=monitor pid=\d+ ")
        finally:
            assert stop(process) == 0
        assert " exit=0 " in end, "\n".join(out.lines)
    events = [
        json.loads(line)
        for line in (queue / "events.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [e["id"] for e in events if e["type"] == "event"] == [
        "pr:7",
        f"ci:7:{'c' * 12}:1:success",
    ]
    assert [(e["ok"], e["upto"]) for e in events if e["type"] == "wake"] == [(True, 2)]
    assert (fake / "woken.log").read_text(encoding="utf-8") == "term_coord\n"
    log = (queue / "monitor.log").read_text(encoding="utf-8").splitlines()
    polls = [line.split()[0] for line in log if " poll " in line]
    # MONITOR_NOW: each poll judged at its trigger time on serve's (injected) clock.
    assert polls == ["2026-10-25T12:02:00Z", "2026-10-25T12:03:00Z"]
    assert not (serve_tree.data / "logs" / "events.jsonl").exists()


# #342: news-llm switched off from the env file, and the day's missed daily at start ------


@pytest.mark.parametrize(
    "value, skipped",
    [
        ("1", True),
        ("true", True),
        ("YES", True),
        (" on ", True),
        ("", False),
        ("0", False),
        ("false", False),
        ("Off", False),
        (None, False),
    ],
)
def test_stock_skip_news_llm_switches_news_llm_off(
    tmp_path, monkeypatch, value, skipped
):
    """Decision 6 of #342: the env file (compose env_file) reaches serve's environment."""

    if value is None:
        monkeypatch.delenv(serve.SKIP_NEWS_LLM_ENV, raising=False)
    else:
        monkeypatch.setenv(serve.SKIP_NEWS_LLM_ENV, value)
    args = serve_args("--data-dir", str(tmp_path))
    assert serve.argument_problem(args) is None
    runner = serve.Serve(args)
    news, _ = runner.command("news", runner.now())
    assert ("--skip-news-llm" in news) is skipped
    daily, _ = runner.command("daily", runner.now())
    assert "--skip-news-llm" not in daily


def test_the_option_skips_news_llm_whatever_the_variable_says(tmp_path, monkeypatch):
    monkeypatch.setenv(serve.SKIP_NEWS_LLM_ENV, "0")
    runner = serve.Serve(serve_args("--data-dir", str(tmp_path), "--skip-news-llm"))
    assert "--skip-news-llm" in runner.command("news", runner.now())[0]


@pytest.mark.parametrize("value", ["2", "skip", "y"])
def test_a_bad_stock_skip_news_llm_is_refused(monkeypatch, value):
    monkeypatch.setenv(serve.SKIP_NEWS_LLM_ENV, value)
    problem = serve.argument_problem(serve_args())
    assert problem and serve.SKIP_NEWS_LLM_ENV in problem


def test_the_env_example_documents_stock_skip_news_llm():
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert re.search(r"^STOCK_SKIP_NEWS_LLM=$", text, re.M), text


# A Monday and a Saturday (Taipei).
MONDAY = "2026-11-02"
SATURDAY = "2026-11-07"


def _runs_db(data: Path, *rows: tuple[str, str]) -> None:
    data.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(data / "stock.db") as conn:
        conn.execute(
            "CREATE TABLE schedule_runs (id INTEGER PRIMARY KEY, job TEXT, "
            "target_date DATE, status TEXT)"
        )
        conn.executemany(
            "INSERT INTO schedule_runs (job, target_date, status) VALUES ('daily', ?, ?)",
            rows,
        )
    conn.close()


def _catchup(data: Path, now: str):
    runner = serve.Serve(serve_args("--data-dir", str(data), "--now", now))
    jobs = {job.id: job for job in runner.scheduler().get_jobs()}
    return runner.missed_daily(), jobs.get("daily-catchup")


@pytest.mark.parametrize(
    "rows, now, reason",
    [
        # Started after 21:30 (#466) on a weekday with no complete daily of the day:
        # run it once.
        ((), f"{MONDAY}T21:35", "not_complete"),
        (((MONDAY, "running"),), f"{MONDAY}T21:30", "not_complete"),
        # 21:30 failed, restarted before 23:00: no wait for the 23:00 retry.
        (((MONDAY, "failed"), (MONDAY, "skipped")), f"{MONDAY}T22:10", "not_complete"),
        (((MONDAY, "non_trading_unconfirmed"),), f"{MONDAY}T22:00", "not_complete"),
        # 21:30 and 23:00 both incomplete, restarted after 23:00.
        (((MONDAY, "partial"), (MONDAY, "failed")), f"{MONDAY}T23:20", "not_complete"),
        # The day before does not count.
        (((("2026-10-30", "success")),), f"{MONDAY}T21:35", "not_complete"),
        # Complete, too early, or a weekend: nothing at start.
        (((MONDAY, "failed"), (MONDAY, "success")), f"{MONDAY}T21:50", None),
        (((MONDAY, "non_trading_day"),), f"{MONDAY}T22:00", None),
        # 21:30 succeeded; the 23:00 refetch is not caught up after a restart.
        (((MONDAY, "success"), (MONDAY, "skipped")), f"{MONDAY}T23:20", None),
        # Before 21:30: the old 18:30 time no longer counts.
        ((), f"{MONDAY}T19:05", None),
        ((), f"{MONDAY}T21:29", None),
        ((), f"{SATURDAY}T21:35", None),
    ],
)
def test_serve_runs_the_missed_daily_of_the_day_once_at_start(
    tmp_path, rows, now, reason
):
    """Decision 5 of #342: a scheduler (re)created after 21:30 runs that day's daily."""

    _runs_db(tmp_path / "data", *rows)
    missed, catchup = _catchup(tmp_path / "data", now)
    assert missed == reason
    if reason is None:
        assert catchup is None
    else:
        assert catchup is not None and catchup.args == ("daily",)
        assert type(catchup.trigger).__name__ == "DateTrigger"
        # As soon as the scheduler starts, on the real clock.
        wait = catchup.trigger.run_date - datetime.now(TAIPEI)
        assert abs(wait.total_seconds()) < 60


def test_a_volume_without_a_database_runs_no_daily_at_start(tmp_path):
    assert _catchup(tmp_path / "data", f"{MONDAY}T21:35") == (None, None)


def test_an_unreadable_run_table_still_runs_the_daily_at_start(tmp_path):
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    sqlite3.connect(data / "stock.db").close()
    missed, catchup = _catchup(data, f"{MONDAY}T21:35")
    assert missed == "unreadable:OperationalError"
    assert catchup is not None


def test_the_catchup_reads_the_statuses_a_daily_counts_as_complete():
    from worker.schedule_runs import COMPLETE_STATUSES

    assert set(serve.DAILY_COMPLETE_STATUSES) == set(COMPLETE_STATUSES)


def test_the_catchup_follows_the_first_daily_time(tmp_path):
    _runs_db(tmp_path / "data")
    runner = serve.Serve(
        serve_args(
            "--data-dir",
            str(tmp_path / "data"),
            "--daily-times",
            "21:30,17:00",
            "--now",
            f"{MONDAY}T17:10",
        )
    )
    assert runner.missed_daily() == "not_complete"


# Maintenance mode (#468) ---------------------------------------------------------------


def _maintenance_on(data: Path, reason: str = "技術回測") -> Path:
    """What ``worker.cli maintenance on`` writes (the format in worker/job.py)."""

    path = data / "locks" / "maintenance"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"since_epoch": time.time(), "reason": reason}, ensure_ascii=False),
        encoding="utf-8",
    )
    return path


def _wait(condition, what: str, timeout: float = 90) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError(f"not within {timeout} s: {what}")
        time.sleep(0.1)


def test_in_maintenance_serve_skips_daily_and_news_and_runs_the_watchdog_and_monitor(
    serve_tree, monkeypatch, capsys
):
    """AC-1: daily and news skip with the reason logged, no worker; the watchdog and the
    monitor go on; once maintenance is off, daily and news run their workers again."""

    from apscheduler.triggers.interval import IntervalTrigger

    in_tree(serve_tree, monkeypatch)
    every = {"daily": 1, "news": 1, "watchdog": 2, "monitor": 1}
    monkeypatch.setattr(
        serve,
        "triggers",
        lambda args: {
            name: IntervalTrigger(seconds=seconds, timezone=TAIPEI)
            for name, seconds in every.items()
        },
    )
    monkeypatch.setattr(serve, "MAINTENANCE_POLL_SECONDS", 0.5)
    # The monitor needs gh and Orca; that serve starts it is the point (monitor.sh
    # itself knows nothing of maintenance mode).
    polls = serve_tree.root / "monitor-polls"
    command = serve.Serve.command

    def fake_monitor(self, name, at):
        if name != "monitor":
            return command(self, name, at)
        return ["/bin/sh", "-c", f'echo poll >> "{polls}"'], dict(os.environ)

    monkeypatch.setattr(serve.Serve, "command", fake_monitor)
    marker = _maintenance_on(serve_tree.data)
    runner = serve.Serve(
        serve_args(
            "--data-dir",
            str(serve_tree.data),
            "--monitor",
            "record-only",
            "--watchdog-dry-run",
            *NO_MEMORY_CHECK,
        )
    )
    scheduler = runner.scheduler()
    thread = threading.Thread(target=scheduler.start, daemon=True)
    thread.start()
    watchdog_log = serve_tree.logs / "watchdog.log"
    try:

        def skipped(name: str) -> int:
            return serve_tree.log(name).count("===== skipped reason=maintenance (")

        _wait(lambda: skipped("daily") >= 2 and skipped("news") >= 2, "skipped jobs")
        _wait(
            lambda: watchdog_log.exists()
            and " maintenance_on " in watchdog_log.read_text(encoding="utf-8"),
            "a watchdog run that saw maintenance",
        )
        _wait(
            lambda: polls.exists() and len(polls.read_text().split()) >= 2,
            "monitor polls",
        )
        assert serve_tree.calls() == []  # no worker: nothing reached the database
        for name in ("daily", "news"):
            log = serve_tree.log(name)
            reasons = re.findall(r"^===== skipped reason=(\w+)", log, re.M)
            assert set(reasons) == {"maintenance"}
            # Every skip ended 0 (the end lines of the runs still going come later).
            assert {exit for _, exit in re.findall(JOB_END, log, re.M)} == {"0"}
        marker.unlink()
        _wait(lambda: {"daily", "news"} <= set(serve_tree.steps()), "workers again")
    finally:
        scheduler.shutdown(wait=True)
        thread.join(timeout=60)
    assert " serve maintenance_off" in capsys.readouterr().out


JOB_END = r"^===== (\S+) end exit=(\d+)"


def _deferred(data: Path, now: str):
    runner = serve.Serve(serve_args("--data-dir", str(data), "--now", now))
    scheduler = runner.scheduler()
    return runner, scheduler, {scheduled.id for scheduled in scheduler.get_jobs()}


def test_the_end_of_maintenance_runs_the_missed_daily_once(tmp_path, capsys):
    """A serve that starts in maintenance waits; turning it off runs the day's daily."""

    data = tmp_path / "data"
    _runs_db(data, (MONDAY, "partial"))
    marker = _maintenance_on(data)
    runner, scheduler, jobs = _deferred(data, f"{MONDAY}T23:20")
    assert "daily-catchup" not in jobs
    assert " serve catchup_deferred job=daily reason=not_complete maintenance=on" in (
        capsys.readouterr().out
    )
    runner.watch_maintenance()  # still on: nothing
    assert "daily-catchup" not in {s.id for s in scheduler.get_jobs()}
    marker.unlink()
    runner.watch_maintenance()
    out = capsys.readouterr().out
    assert " serve maintenance_off" in out
    assert " serve catchup job=daily reason=not_complete" in out
    catchup = {s.id: s for s in scheduler.get_jobs()}["daily-catchup"]
    assert catchup.args == ("daily",)
    runner.watch_maintenance()  # off and off: nothing more
    assert "maintenance_off" not in capsys.readouterr().out


def test_the_end_of_maintenance_after_a_complete_daily_runs_nothing(tmp_path, capsys):
    data = tmp_path / "data"
    _runs_db(data, (MONDAY, "success"))
    marker = _maintenance_on(data)
    runner, scheduler, _ = _deferred(data, f"{MONDAY}T23:20")
    marker.unlink()
    runner.watch_maintenance()
    assert "daily-catchup" not in {s.id for s in scheduler.get_jobs()}


def test_maintenance_turned_on_while_serve_runs_is_printed(tmp_path, capsys):
    data = tmp_path / "data"
    runner, _, _ = _deferred(data, f"{MONDAY}T10:00")
    _maintenance_on(data, reason="init-db 0025")
    runner.watch_maintenance()
    assert " serve maintenance_on since=" in capsys.readouterr().out


def test_serve_holds_its_lock_while_it_runs(serve_tree):
    """The backfill and backtest guard tells a running scheduler by this lock."""

    lock = job.lock_path(serve_tree.data, job.SERVE_LOCK)
    process = serve_tree.start_serve()
    out = Output(process)
    try:
        out.wait_for(r" serve ready .* maintenance=off$")
        assert job.lock_held(lock)
    finally:
        # A SIGTERM right after `ready` may come before the scheduler runs: still a
        # clean stop (CI run 41949855780 hung there).
        assert stop(process, out) == 0
    assert not job.lock_held(lock)


def test_a_sigterm_before_the_scheduler_starts_still_stops_serve(tmp_path, monkeypatch):
    """docker stop right after the container started (#468 CI run 41949855780): the
    signal lands after `ready`, before the scheduler runs. serve used to raise
    SchedulerNotRunningError there, or, inside start(), ignore it and run on."""

    if not ON_LINUX:
        pytest.skip("worker.serve runs on Linux only (#333)")
    from apscheduler.schedulers.blocking import BlockingScheduler

    start = BlockingScheduler.start

    def signalled_start(self, *args, **kwargs):
        os.kill(os.getpid(), signal.SIGTERM)  # the handler runs here, before start
        return start(self, *args, **kwargs)

    monkeypatch.setattr(BlockingScheduler, "start", signalled_start)
    previous = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
    try:
        code = serve.run(serve_args("--data-dir", str(tmp_path / "data")))
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)
    assert code == 0


def test_a_sigterm_the_main_thread_does_not_see_still_stops_serve(
    tmp_path, monkeypatch
):
    """#503 (master CI 3720acb): CPython runs a Python signal handler only when the main
    thread next checks for signals. A SIGTERM that lands after its last check, as it
    goes into the scheduler's wait, waited there for the next job: the 60-second
    maintenance watch, past the test's stop timeout. Sent to another thread, a SIGTERM
    is in that state every time; serve has to stop at once all the same."""

    if not ON_LINUX:
        pytest.skip("worker.serve runs on Linux only (#333)")
    from apscheduler.schedulers.blocking import BlockingScheduler

    # Nothing due for the next 20 s: the main thread waits that long.
    monkeypatch.setattr(serve, "triggers", lambda args: {})
    monkeypatch.setattr(serve, "MAINTENANCE_POLL_SECONDS", 20)
    started = threading.Event()
    start = BlockingScheduler.start

    def noted_start(self, *args, **kwargs):
        started.set()
        return start(self, *args, **kwargs)

    monkeypatch.setattr(BlockingScheduler, "start", noted_start)
    sent: list[float] = []

    def sigterm_on_this_thread() -> None:
        started.wait(30)
        time.sleep(0.5)  # the main thread is in the scheduler's wait by now
        sent.append(time.monotonic())
        signal.pthread_kill(threading.get_ident(), signal.SIGTERM)

    other = threading.Thread(target=sigterm_on_this_thread, daemon=True)
    previous = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
    other.start()
    try:
        code = serve.run(serve_args("--data-dir", str(tmp_path / "data")))
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)
    stopped = time.monotonic()
    other.join(timeout=5)
    assert code == 0
    assert sent, "the scheduler never started"
    assert stopped - sent[0] < 5, (
        f"serve stopped {stopped - sent[0]:.1f} s after SIGTERM"
    )


def test_a_daily_skipped_for_maintenance_runs_when_it_ends_and_2300_does_not_again(
    serve_tree, monkeypatch, capsys
):
    """#468 AC-6, on the verify fixture database with the real daily: in maintenance at
    21:30, the daily skips (no row); maintenance ends at 22:10 and serve runs the day's
    daily at once; it succeeds, so 23:00 only records already_complete (its refetch)."""

    from apscheduler.events import EVENT_JOB_ERROR, EVENT_JOB_EXECUTED

    tree = serve_tree
    built = subprocess.run(
        [
            sys.executable,
            str(ROOT / "tools" / "verify" / "fixture_db.py"),
            "--dest",
            str(tree.data),
        ],
        capture_output=True,
        text=True,
        timeout=600,
    )
    assert built.returncode == 0, built.stderr
    db = tree.data / "stock.db"
    with sqlite3.connect(db) as conn:
        before = conn.execute(
            "SELECT coalesce(max(id), 0) FROM schedule_runs"
        ).fetchone()[0]
    conn.close()
    in_tree(
        tree,
        monkeypatch,
        real_daily=Path(__file__).with_name("job_daily_child.py"),
        real_backend=ROOT / "backend",
    )
    monkeypatch.setenv("JOB_DAILY_CHILD_COLLECT_PARTIAL", str(tree.root / "never"))
    marker = _maintenance_on(tree.data, reason="技術回測")
    _fire_scheduled_daily(tree, "2026-10-16T21:29:58")
    assert "===== skipped reason=maintenance (" in tree.log("daily")

    def rows():
        with sqlite3.connect(db) as conn:
            found = conn.execute(
                "SELECT id, status, summary_json FROM schedule_runs"
                " WHERE job = 'daily' AND id > ? ORDER BY id",
                (before,),
            ).fetchall()
        conn.close()
        return found

    assert rows() == []  # nothing written in maintenance
    # 22:10: the serve that has run all evening sees the marker go.
    runner = serve.Serve(
        serve_args(
            "--data-dir",
            str(tree.data),
            *NO_MEMORY_CHECK,
            "--claude-cli",
            str(tree.root / "no-claude"),
            "--now",
            "2026-10-16T22:10:00",
        )
    )
    scheduler = runner.scheduler()
    assert scheduler.get_job("daily-catchup") is None  # deferred while on
    done = threading.Event()
    scheduler.add_listener(
        lambda event: event.job_id == "daily-catchup" and done.set(),
        EVENT_JOB_EXECUTED | EVENT_JOB_ERROR,
    )
    thread = threading.Thread(target=scheduler.start, daemon=True)
    thread.start()
    try:
        marker.unlink()
        runner.watch_maintenance()
        assert done.wait(timeout=300), "no catch-up daily after maintenance ended"
    finally:
        scheduler.shutdown(wait=True)
        thread.join(timeout=60)
    out = capsys.readouterr().out
    assert " serve maintenance_off" in out
    assert " serve catchup job=daily reason=not_complete" in out
    ((catchup_id, catchup_status, _),) = rows()
    assert catchup_status == "success"
    _fire_scheduled_daily(tree, "2026-10-16T22:59:58")
    (_, _, _), (_, second_status, raw) = rows()
    second = json.loads(raw)
    assert second_status == "skipped"
    assert second["reason"] == "already_complete"
    assert second["related_run_id"] == catchup_id


def test_serve_expires_the_maintenance_of_a_command_that_stopped_beating(
    tmp_path, capsys
):
    """#468 AC-5: a holder killed without its finally (SIGKILL, OOM) beats no more; after
    10 minutes serve removes its marker, logs expired and runs the missed daily."""

    data = tmp_path / "data"
    _runs_db(data, (MONDAY, "partial"))
    now = time.time()
    marker = data / "locks" / "maintenance"
    marker.parent.mkdir(parents=True)
    marker.write_text(
        json.dumps(
            {
                "since_epoch": now - 3600,
                "reason": "backtest --start-date 2025-11-04",
                "owner": "command",
                "command": "backtest",
                "host": "c0ffee",
                "pid": 4242,
                "token": "c0ffee:4242:1",
                "heartbeat_epoch": now - 9 * 60,
            }
        ),
        encoding="utf-8",
    )
    runner, scheduler, jobs = _deferred(data, f"{MONDAY}T22:10")
    runner.watch_maintenance()  # 9 minutes without a beat: still held
    assert marker.exists() and "daily-catchup" not in jobs
    beat = json.loads(marker.read_text(encoding="utf-8"))
    beat["heartbeat_epoch"] = now - 11 * 60
    marker.write_text(json.dumps(beat), encoding="utf-8")
    runner.watch_maintenance()
    assert not marker.exists()
    out = capsys.readouterr().out
    assert ' serve maintenance_expired owner="backtest" pid=4242 ' in out
    assert " serve maintenance_off" in out
    assert "daily-catchup" in {s.id for s in scheduler.get_jobs()}
    (record,) = [
        json.loads(line)
        for line in (data / "logs" / "maintenance.log").read_text("utf-8").splitlines()
    ]
    assert record["event"] == "expired" and record["owner"] == "backtest"
    assert record["pid"] == 4242 and record["heartbeat_age_minutes"] >= 11


def test_a_maintenance_mode_turned_on_by_hand_never_expires(tmp_path):
    data = tmp_path / "data"
    marker = _maintenance_on(data)
    beat = json.loads(marker.read_text(encoding="utf-8"))
    beat["since_epoch"] = time.time() - 30 * 3600
    marker.write_text(json.dumps(beat), encoding="utf-8")
    runner, _, _ = _deferred(data, f"{MONDAY}T10:00")
    runner.watch_maintenance()
    assert marker.exists()


# The us job: index-bars us-collect, Tuesday to Saturday 07:30, 08:30 and 09:30 (#568, #681) --


def test_the_us_job_fires_tuesday_to_saturday_at_0730_0830_and_0930():
    triggers = serve.triggers(serve_args())
    monday = datetime(2026, 11, 9, tzinfo=TAIPEI)
    times = fire_times(triggers["us"], monday, monday + timedelta(days=7))
    assert [moment.strftime("%a %H:%M") for moment in times] == [
        f"{day} {hm}"
        for day in ("Tue", "Wed", "Thu", "Fri", "Sat")
        for hm in ("07:30", "08:30", "09:30")
    ]
    # Away from news, which runs on the even hours.
    news = set(fire_times(triggers["news"], monday, monday + timedelta(days=7)))
    assert not news & set(times)
    other = serve.triggers(serve_args("--us-times", "07:15"))
    assert [
        t.strftime("%H:%M")
        for t in fire_times(other["us"], monday, monday + timedelta(days=2))
    ] == ["07:15"]


@pytest.mark.parametrize(
    "us_session, close_in_taipei",
    [
        # US summer time (EDT, UTC-4): the 16:00 close is 04:00 the next Taipei day.
        ("2026-07-14", "2026-07-15 04:00"),
        # US winter time (EST, UTC-5): 05:00 (#681 AC-1's four mornings).
        ("2026-11-12", "2026-11-13 05:00"),
    ],
)
def test_every_us_time_is_after_the_us_close_and_two_before_the_open(
    us_session, close_in_taipei
):
    """#681 decision 6869771833: FinMind never had D - 1 at 06:30 but always by
    09:30, so the us times are after the close in both US summer and winter
    time, and the first two before the 09:00 Taiwan open."""

    from zoneinfo import ZoneInfo

    close = datetime.fromisoformat(f"{us_session}T16:00").replace(
        tzinfo=ZoneInfo("America/New_York")
    )
    taipei = close.astimezone(TAIPEI)
    assert taipei.strftime("%Y-%m-%d %H:%M") == close_in_taipei
    assert (taipei.hour, taipei.minute) <= serve.US_LATEST_CLOSE_TAIPEI
    times = serve._us_times(serve.US_TIMES)
    assert times == [(7, 30), (8, 30), (9, 30)]
    day = taipei.date()
    for hour, minute in times:
        fire = datetime(day.year, day.month, day.day, hour, minute, tzinfo=TAIPEI)
        # At least two hours after the close: 06:30, 1.5 hours after it, never had it.
        assert fire - taipei >= timedelta(hours=2)
    before_open = [t for t in times if t < serve.TW_OPEN_TAIPEI]
    assert before_open == [(7, 30), (8, 30)]
    assert min(times) == before_open[0]


def test_the_us_command_is_job_us_with_dailys_memory_threshold(tmp_path):
    data = tmp_path / "data"
    runner = serve.Serve(serve_args("--data-dir", str(data)))
    command, environment = runner.command("us", runner.now())
    assert command == [
        sys.executable,
        "-X",
        "utf8",
        "-m",
        "worker.cli",
        "job",
        "us",
        "--trigger",
        "scheduler",
        "--data-dir",
        str(data),
        "--log-dir",
        str(data / "logs"),
        # The low-memory rule is daily's: the same 2 GB.
        "--min-free-memory-gb",
        f"{serve.DAILY_MIN_FREE_MEMORY_GB:g}",
    ]
    assert serve.DAILY_MIN_FREE_MEMORY_GB == 2.0
    assert environment["STOCK_DB_PATH"] == str(data / "stock.db")
    switched = serve.Serve(
        serve_args(
            "--data-dir",
            str(data),
            "--us-time-limit-minutes",
            "7",
            "--us-min-free-memory-gb",
            "3",
            "--now",
            "2026-11-10T07:29:50",
        )
    )
    argv = switched.command("us", switched.now())[0]
    assert argv[argv.index("--min-free-memory-gb") + 1] == "3"
    assert argv[-4:] == ["--time-limit-minutes", "7", "--date", "2026-11-10"]
    # The backstop is past the job's own limit, as for daily and news.
    assert runner.backstop("us") == (job.TIME_LIMIT_MINUTES["us"] + 5) * 60


TUESDAY = "2026-11-10"


def _us_runs_db(data: Path, *rows: tuple[str, str]) -> None:
    _runs_db(data)
    with sqlite3.connect(data / "stock.db") as conn:
        conn.execute(
            "CREATE TABLE ingestion_runs (id INTEGER PRIMARY KEY, run_type TEXT, "
            "run_date DATE, status TEXT)"
        )
        conn.executemany(
            "INSERT INTO ingestion_runs (run_type, run_date, status) "
            "VALUES ('us_index_collect', ?, ?)",
            rows,
        )
        # Another run type of the day does not count.
        conn.execute(
            "INSERT INTO ingestion_runs (run_type, run_date, status) "
            "VALUES ('collect', ?, 'success')",
            (TUESDAY,),
        )
    conn.close()


def _us_catchup(data: Path, now: str):
    runner = serve.Serve(serve_args("--data-dir", str(data), "--now", now))
    jobs = {job.id: job for job in runner.scheduler().get_jobs()}
    return runner.missed_us(), jobs.get("us-catchup")


@pytest.mark.parametrize(
    "rows, now, reason",
    [
        # A missed 07:30 (container down at the time): run once at start.
        ((), f"{TUESDAY}T07:40", "not_complete"),
        (((TUESDAY, "failed"),), f"{TUESDAY}T08:00", "not_complete"),
        (((TUESDAY, "partial"),), f"{TUESDAY}T10:00", "not_complete"),
        (((TUESDAY, "skipped"),), f"{TUESDAY}T10:00", "not_complete"),
        (((TUESDAY, "running"),), f"{TUESDAY}T10:00", "not_complete"),
        (((SATURDAY, "failed"),), f"{SATURDAY}T21:35", "not_complete"),
        # The day before does not count.
        ((("2026-11-09", "success"),), f"{TUESDAY}T07:40", "not_complete"),
        # Complete, too early, or Sunday and Monday (no US session to fetch).
        (((TUESDAY, "failed"), (TUESDAY, "success")), f"{TUESDAY}T07:40", None),
        (((TUESDAY, "already_complete"),), f"{TUESDAY}T10:00", None),
        ((), f"{TUESDAY}T07:29", None),
        ((), "2026-11-08T10:00", None),
        ((), f"{MONDAY}T10:00", None),
    ],
)
def test_serve_runs_the_missed_us_job_of_the_day_once_at_start(
    tmp_path, rows, now, reason
):
    _us_runs_db(tmp_path / "data", *rows)
    missed, catchup = _us_catchup(tmp_path / "data", now)
    assert missed == reason
    if reason is None:
        assert catchup is None
    else:
        assert catchup is not None and catchup.args == ("us",)
        assert type(catchup.trigger).__name__ == "DateTrigger"
        wait = catchup.trigger.run_date - datetime.now(TAIPEI)
        assert abs(wait.total_seconds()) < 60


def test_the_us_catchup_follows_the_first_us_time_and_its_statuses(tmp_path):
    _us_runs_db(tmp_path / "data")
    runner = serve.Serve(
        serve_args(
            "--data-dir",
            str(tmp_path / "data"),
            "--us-times",
            "09:30,05:45",
            "--now",
            f"{TUESDAY}T05:50",
        )
    )
    assert runner.missed_us() == "not_complete"
    from worker import us_index_bars

    assert serve.US_RUN_TYPE == us_index_bars.RUN_TYPE


def test_the_end_of_maintenance_runs_the_missed_us_job_once(tmp_path, capsys):
    data = tmp_path / "data"
    _us_runs_db(data, (TUESDAY, "skipped"))
    marker = _maintenance_on(data)
    runner, scheduler, jobs = _deferred(data, f"{TUESDAY}T09:40")
    assert "us-catchup" not in jobs
    assert " serve catchup_deferred job=us reason=not_complete maintenance=on" in (
        capsys.readouterr().out
    )
    marker.unlink()
    runner.watch_maintenance()
    assert " serve catchup job=us reason=not_complete" in capsys.readouterr().out
    assert {s.id: s for s in scheduler.get_jobs()}["us-catchup"].args == ("us",)


# notify (#728) ---------------------------------------------------------------------


def test_notify_fires_monday_to_friday_at_0845():
    triggers = serve.triggers(serve_args())
    monday = datetime(2026, 11, 9, tzinfo=TAIPEI)
    times = fire_times(triggers["notify"], monday, monday + timedelta(days=7))
    assert [moment.strftime("%a %H:%M") for moment in times] == [
        f"{day} 08:45" for day in ("Mon", "Tue", "Wed", "Thu", "Fri")
    ]
    # Apart from the other jobs' times: none of them waits for it, nor it for them.
    for name in ("daily", "news", "us"):
        other = set(fire_times(triggers[name], monday, monday + timedelta(days=7)))
        assert not other & set(times), name


def test_the_notify_command_sends_with_its_own_log_and_no_job_wrapper(tmp_path):
    data = tmp_path / "data"
    runner = serve.Serve(serve_args("--data-dir", str(data)))
    command, environment = runner.command("notify", runner.now())
    assert command == [
        sys.executable,
        "-X",
        "utf8",
        "-m",
        "worker.cli",
        "notify",
        "--send",
        "--trigger",
        "scheduler",
        "--log-dir",
        str(data / "logs"),
    ]
    assert environment["STOCK_DATA_DIR"] == str(data)
    assert environment["STOCK_DB_PATH"] == str(data / "stock.db")
    injected = serve.Serve(
        serve_args("--data-dir", str(data), "--now", "2026-11-16T08:44:50")
    )
    # The injected time itself: the job checks 08:45 to 13:30 on it (review 6882303076).
    argv = injected.command("notify", injected.now())[0]
    assert argv[-2] == "--now"
    assert argv[-1].startswith("2026-11-16T08:44:5") and argv[-1].endswith("+08:00")
    assert runner.backstop("notify") == (5 + 5) * 60


def _notify_log(data: Path, day: str, *results: str) -> None:
    logs = data / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / f"notify-{day.replace('-', '')}.log").write_text(
        "".join(
            f"===== {day}T08:45:00+08:00 start job=notify\n--- result {result}\n"
            f"===== {day}T08:45:01+08:00 end exit=0 seconds=1\n"
            for result in results
        ),
        encoding="utf-8",
    )


def _notify_catchup(data: Path, now: str):
    runner = serve.Serve(serve_args("--data-dir", str(data), "--now", now))
    jobs = {scheduled.id: scheduled for scheduled in runner.scheduler().get_jobs()}
    return runner.missed_notify(), jobs.get("notify-catchup")


@pytest.mark.parametrize(
    "results, now, reason",
    [
        # Restarted after 08:45 with nothing sent: once, at start.
        ((), f"{MONDAY}T09:10", "not_sent"),
        (("status=failed reason=http_502",), f"{MONDAY}T10:00", "not_sent"),
        (("status=skipped reason=already_running",), f"{MONDAY}T08:50", "not_sent"),
        # A token set after 08:45 and a recreated scheduler (review 6882303076 item 5).
        (
            ("status=not_configured missing=TELEGRAM_BOT_TOKEN",),
            f"{MONDAY}T09:10",
            "not_sent",
        ),
        # The day is done: sent or a closed day.
        (("status=sent attempts=1 message_id=7",), f"{MONDAY}T09:10", None),
        (("status=skipped reason=non_trading_day",), f"{MONDAY}T09:10", None),
        # Before 08:45, after the close's 13:30, or a weekend.
        ((), f"{MONDAY}T08:44", None),
        ((), f"{MONDAY}T13:30", None),
        ((), f"{SATURDAY}T09:10", None),
    ],
)
def test_serve_sends_the_missed_message_of_the_day_once_at_start(
    tmp_path, results, now, reason
):
    data = tmp_path / "data"
    _runs_db(data)
    if results:
        _notify_log(data, MONDAY, *results)
    missed, catchup = _notify_catchup(data, now)
    assert missed == reason
    if reason is None:
        assert catchup is None
    else:
        assert catchup is not None and catchup.args == ("notify",)
        assert type(catchup.trigger).__name__ == "DateTrigger"


def test_a_volume_without_a_database_sends_no_message_at_start(tmp_path):
    assert _notify_catchup(tmp_path / "data", f"{MONDAY}T09:10") == (None, None)


def test_the_missed_message_is_sent_in_maintenance_mode_too(tmp_path, capsys):
    """notify only reads the database (#728 decision 6881879639): no deferral."""

    data = tmp_path / "data"
    _runs_db(data)
    _maintenance_on(data)
    runner, scheduler, jobs = _deferred(data, f"{MONDAY}T09:10")
    assert "notify-catchup" in jobs
    out = capsys.readouterr().out
    assert " serve catchup job=notify reason=not_sent" in out
    assert "catchup_deferred job=notify" not in out


# preopen (#755) --------------------------------------------------------------------


def test_preopen_fires_monday_to_friday_at_0820_apart_from_the_other_jobs():
    triggers = serve.triggers(serve_args())
    monday = datetime(2026, 11, 16, tzinfo=TAIPEI)
    week = monday + timedelta(days=7)
    times = fire_times(triggers["preopen"], monday, week)
    assert [moment.strftime("%a %H:%M") for moment in times] == [
        f"{day} 08:20" for day in ("Mon", "Tue", "Wed", "Thu", "Fri")
    ]
    for name in ("daily", "news", "us", "notify", "watchdog"):
        other = set(fire_times(triggers[name], monday, week))
        assert not other & set(times), name
    # After the 08:00 news run (2 to 4 minutes, #755 AC-1) and before us and notify.
    for moment in times:
        news = [
            when
            for when in fire_times(triggers["news"], monday, week)
            if when.date() == moment.date() and when < moment
        ]
        assert moment - max(news) == timedelta(minutes=20)
        assert (moment.hour, moment.minute) < notify.SEND_TIME


def test_the_preopen_command_has_its_own_log_and_no_job_wrapper(tmp_path):
    data = tmp_path / "data"
    runner = serve.Serve(serve_args("--data-dir", str(data)))
    command, environment = runner.command("preopen", runner.now())
    assert command == [
        sys.executable,
        "-X",
        "utf8",
        "-m",
        "worker.cli",
        "preopen",
        "--trigger",
        "scheduler",
        "--log-dir",
        str(data / "logs"),
    ]
    assert environment["STOCK_DB_PATH"] == str(data / "stock.db")
    injected = serve.Serve(
        serve_args("--data-dir", str(data), "--now", "2026-11-16T08:19:50")
    )
    argv = injected.command("preopen", injected.now())[0]
    assert argv[-2] == "--now" and argv[-1].startswith("2026-11-16T08:19:5")
    # The 10-minute wait for news and the check, then serve's 5 minutes.
    assert runner.backstop("preopen") == (15 + 5) * 60


def _preopen_log(data: Path, day: str, *results: str) -> None:
    logs = data / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / f"preopen-{day.replace('-', '')}.log").write_text(
        "".join(
            f"===== {day}T08:20:00+08:00 start job=preopen\n--- result {result}\n"
            f"===== {day}T08:20:01+08:00 end exit=0 seconds=1\n"
            for result in results
        ),
        encoding="utf-8",
    )


@pytest.mark.parametrize(
    "results, now, reason",
    [
        ((), f"{MONDAY}T09:10", "not_checked"),
        (
            ("status=failed reason=error:OperationalError",),
            f"{MONDAY}T10:00",
            "not_checked",
        ),
        (("status=skipped reason=already_running",), f"{MONDAY}T08:25", "not_checked"),
        (("status=checked list_date=2026-10-30",), f"{MONDAY}T09:10", None),
        (("status=skipped reason=already_checked",), f"{MONDAY}T09:10", None),
        (("status=skipped reason=non_trading_day",), f"{MONDAY}T09:10", None),
        (
            ("status=skipped reason=no_list list_date=2026-10-30",),
            f"{MONDAY}T09:10",
            None,
        ),
        ((), f"{MONDAY}T08:19", None),
        ((), f"{MONDAY}T13:30", None),
        ((), f"{SATURDAY}T09:10", None),
    ],
)
def test_serve_runs_the_missed_preopen_check_once_at_start(
    tmp_path, results, now, reason
):
    data = tmp_path / "data"
    _runs_db(data)
    if results:
        _preopen_log(data, MONDAY, *results)
    runner = serve.Serve(serve_args("--data-dir", str(data), "--now", now))
    jobs = {scheduled.id: scheduled for scheduled in runner.scheduler().get_jobs()}
    assert runner.missed_preopen() == reason
    if reason is None:
        assert "preopen-catchup" not in jobs
    else:
        assert jobs["preopen-catchup"].args == ("preopen",)


def test_the_missed_preopen_check_waits_for_the_end_of_maintenance(tmp_path, capsys):
    """It writes the database: like daily and us, deferred in maintenance mode."""

    data = tmp_path / "data"
    _runs_db(data)
    _maintenance_on(data)
    runner, scheduler, jobs = _deferred(data, f"{MONDAY}T09:10")
    assert "preopen-catchup" not in jobs
    assert " serve catchup_deferred job=preopen reason=not_checked maintenance=on" in (
        capsys.readouterr().out
    )


# premarket-ai (#1041) ---------------------------------------------------------------


def test_premarket_ai_fires_monday_to_friday_at_0821_after_preopen_before_notify():
    triggers = serve.triggers(serve_args())
    monday = datetime(2026, 11, 16, tzinfo=TAIPEI)
    week = monday + timedelta(days=7)
    times = fire_times(triggers["premarket-ai"], monday, week)
    assert [moment.strftime("%a %H:%M") for moment in times] == [
        f"{day} 08:21" for day in ("Mon", "Tue", "Wed", "Thu", "Fri")
    ]
    for name in ("daily", "news", "us", "night", "preopen", "notify", "watchdog"):
        other = set(fire_times(triggers[name], monday, week))
        assert not other & set(times), name
    for moment in times:
        night = fire_times(triggers["night"], moment - timedelta(hours=1), moment)
        preopen_at = fire_times(
            triggers["preopen"], moment - timedelta(hours=1), moment
        )
        assert night and preopen_at
        assert (moment.hour, moment.minute) < notify.SEND_TIME
    # The job's limit and serve's backstop end before notify at 08:45.
    runner = serve.Serve(serve_args())
    assert runner.backstop("premarket-ai") == (12 + 5) * 60


def test_the_premarket_ai_command_has_its_own_log_and_no_job_wrapper(tmp_path):
    data = tmp_path / "data"
    runner = serve.Serve(serve_args("--data-dir", str(data)))
    command, environment = runner.command("premarket-ai", runner.now())
    assert command == [
        sys.executable,
        "-X",
        "utf8",
        "-m",
        "worker.cli",
        "premarket-ai",
        "--trigger",
        "scheduler",
        "--log-dir",
        str(data / "logs"),
        "--min-free-memory-gb",
        "1",
    ]
    assert environment["STOCK_DB_PATH"] == str(data / "stock.db")
    injected = serve.Serve(
        serve_args(
            "--data-dir",
            str(data),
            "--now",
            "2026-11-16T08:20:50",
            "--claude-cli",
            "/opt/claude",
        )
    )
    argv = injected.command("premarket-ai", injected.now())[0]
    assert argv[-4:-2] == ["--claude-cli", "/opt/claude"]
    assert argv[-2] == "--now" and argv[-1].startswith("2026-11-16T08:20:5")


def _premarket_log(data: Path, day: str, *results: str) -> None:
    logs = data / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / f"premarket-ai-{day.replace('-', '')}.log").write_text(
        "".join(
            f"===== {day}T08:21:00+08:00 start job=premarket-ai\n--- result {result}\n"
            f"===== {day}T08:22:01+08:00 end exit=0 seconds=61\n"
            for result in results
        ),
        encoding="utf-8",
    )


@pytest.mark.parametrize(
    "results, now, reason",
    [
        ((), f"{MONDAY}T08:25", "not_done"),
        (("status=failed reason=rate_limited",), f"{MONDAY}T08:30", "not_done"),
        (("status=rejected reason=coverage",), f"{MONDAY}T08:30", "not_done"),
        (("status=skipped reason=already_running",), f"{MONDAY}T08:25", "not_done"),
        (("status=done session_date=2026-11-02",), f"{MONDAY}T08:30", None),
        (("status=skipped reason=already_done",), f"{MONDAY}T08:30", None),
        (("status=skipped reason=non_trading_day",), f"{MONDAY}T08:30", None),
        ((), f"{MONDAY}T08:20", None),
        # After 08:45 nothing is caught up: the message is out.
        ((), f"{MONDAY}T08:45", None),
        ((), f"{SATURDAY}T08:25", None),
    ],
)
def test_serve_runs_the_missed_premarket_ai_reading_only_before_0845(
    tmp_path, results, now, reason
):
    data = tmp_path / "data"
    _runs_db(data)
    if results:
        _premarket_log(data, MONDAY, *results)
    runner = serve.Serve(serve_args("--data-dir", str(data), "--now", now))
    jobs = {scheduled.id: scheduled for scheduled in runner.scheduler().get_jobs()}
    assert runner.missed_premarket_ai() == reason
    if reason is None:
        assert "premarket-ai-catchup" not in jobs
    else:
        assert jobs["premarket-ai-catchup"].args == ("premarket-ai",)


def test_the_missed_premarket_ai_reading_waits_for_the_end_of_maintenance(
    tmp_path, capsys
):
    data = tmp_path / "data"
    _runs_db(data)
    _maintenance_on(data)
    runner, scheduler, jobs = _deferred(data, f"{MONDAY}T08:25")
    assert "premarket-ai-catchup" not in jobs
    assert (
        " serve catchup_deferred job=premarket-ai reason=not_done maintenance=on"
        in capsys.readouterr().out
    )


# ai-list (#1145) --------------------------------------------------------------------


def test_ai_list_fires_at_the_same_minute_as_premarket_ai_with_its_own_limit():
    triggers = serve.triggers(serve_args())
    monday = datetime(2026, 11, 16, tzinfo=TAIPEI)
    week = monday + timedelta(days=7)
    times = fire_times(triggers["ai-list"], monday, week)
    assert [moment.strftime("%a %H:%M") for moment in times] == [
        f"{day} 08:21" for day in ("Mon", "Tue", "Wed", "Thu", "Fri")
    ]
    assert times == fire_times(triggers["premarket-ai"], monday, week)
    runner = serve.Serve(serve_args())
    assert runner.backstop("ai-list") == (12 + 5) * 60
    assert runner.backstop("premarket-ai") == (12 + 5) * 60
    # Two jobs of their own: the pool runs both at once.
    scheduler = runner.scheduler()
    ids = {scheduled.id for scheduled in scheduler.get_jobs()}
    assert {"premarket-ai", "ai-list"} <= ids
    assert scheduler._executors["default"]._pool._max_workers >= 2
    from worker import ai_list, premarket_ai

    assert ai_list.LOCK != premarket_ai.LOCK and ai_list.LOG_PREFIX != "premarket-ai"


def test_the_ai_list_command_has_its_own_log_and_no_job_wrapper(tmp_path):
    data = tmp_path / "data"
    runner = serve.Serve(serve_args("--data-dir", str(data)))
    command, environment = runner.command("ai-list", runner.now())
    assert command == [
        sys.executable,
        "-X",
        "utf8",
        "-m",
        "worker.cli",
        "ai-list",
        "--trigger",
        "scheduler",
        "--log-dir",
        str(data / "logs"),
        "--min-free-memory-gb",
        "1",
    ]
    assert environment["STOCK_DB_PATH"] == str(data / "stock.db")
    injected = serve.Serve(
        serve_args(
            "--data-dir",
            str(data),
            "--now",
            "2026-11-16T08:20:50",
            "--claude-cli",
            "/opt/claude",
        )
    )
    argv = injected.command("ai-list", injected.now())[0]
    assert argv[-4:-2] == ["--claude-cli", "/opt/claude"]
    assert argv[-2] == "--now" and argv[-1].startswith("2026-11-16T08:20:5")


def test_premarket_ai_and_ai_list_run_at_the_same_time(tmp_path, monkeypatch, capsys):
    """Each child waits for the other's mark: started one after the other, both fail."""

    from apscheduler.triggers.date import DateTrigger

    marks = tmp_path / "marks"
    marks.mkdir()
    child = (
        "import pathlib, sys, time\n"
        "marks = pathlib.Path(sys.argv[1]); name = sys.argv[2]; other = sys.argv[3]\n"
        "(marks / name).touch()\n"
        "give_up = time.monotonic() + 30\n"
        "while not (marks / other).exists():\n"
        "    if time.monotonic() > give_up:\n"
        "        sys.exit(3)\n"
        "    time.sleep(0.05)\n"
    )
    at = datetime.now(TAIPEI) + timedelta(seconds=2)
    monkeypatch.setattr(
        serve,
        "triggers",
        lambda args: {
            name: DateTrigger(run_date=at, timezone=TAIPEI)
            for name in ("premarket-ai", "ai-list")
        },
    )
    runner = serve.Serve(serve_args("--data-dir", str(tmp_path / "data")))
    other = {"premarket-ai": "ai-list", "ai-list": "premarket-ai"}
    monkeypatch.setattr(
        runner,
        "command",
        lambda name, when: (
            [sys.executable, "-c", child, str(marks), name, other[name]],
            dict(os.environ),
        ),
    )
    scheduler = runner.scheduler()
    thread = threading.Thread(target=scheduler.start, daemon=True)
    thread.start()
    out = ""
    try:
        give_up = time.monotonic() + 60
        while time.monotonic() < give_up and out.count(" serve end job=") < 2:
            time.sleep(0.1)
            out += capsys.readouterr().out
    finally:
        scheduler.shutdown(wait=True)
        thread.join(timeout=60)
    out += capsys.readouterr().out
    assert re.search(r" serve end job=premarket-ai pid=\d+ exit=0 ", out), out
    assert re.search(r" serve end job=ai-list pid=\d+ exit=0 ", out), out


def _ai_list_log(data: Path, day: str, *results: str) -> None:
    logs = data / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / f"ai-list-{day.replace('-', '')}.log").write_text(
        "".join(
            f"===== {day}T08:21:00+08:00 start job=ai-list\n--- result {result}\n"
            f"===== {day}T08:22:01+08:00 end exit=0 seconds=61\n"
            for result in results
        ),
        encoding="utf-8",
    )


@pytest.mark.parametrize(
    "results, now, reason",
    [
        ((), f"{MONDAY}T08:25", "not_done"),
        (("status=failed reason=rate_limited",), f"{MONDAY}T08:30", "not_done"),
        (("status=rejected reason=not_in_pool",), f"{MONDAY}T08:30", "not_done"),
        (("status=done session_date=2026-11-02",), f"{MONDAY}T08:30", None),
        (("status=skipped reason=already_done",), f"{MONDAY}T08:30", None),
        (("status=skipped reason=non_trading_day",), f"{MONDAY}T08:30", None),
        ((), f"{MONDAY}T08:20", None),
        ((), f"{MONDAY}T08:45", None),
        ((), f"{SATURDAY}T08:25", None),
    ],
)
def test_serve_runs_the_missed_ai_list_only_before_0845(tmp_path, results, now, reason):
    data = tmp_path / "data"
    _runs_db(data)
    if results:
        _ai_list_log(data, MONDAY, *results)
    # premarket-ai's log says done: the AI list is caught up on its own log.
    _premarket_log(data, MONDAY, "status=done session_date=2026-11-02")
    runner = serve.Serve(serve_args("--data-dir", str(data), "--now", now))
    jobs = {scheduled.id: scheduled for scheduled in runner.scheduler().get_jobs()}
    assert runner.missed_ai_list() == reason
    assert "premarket-ai-catchup" not in jobs
    if reason is None:
        assert "ai-list-catchup" not in jobs
    else:
        assert jobs["ai-list-catchup"].args == ("ai-list",)


def test_the_missed_ai_list_waits_for_the_end_of_maintenance(tmp_path, capsys):
    data = tmp_path / "data"
    _runs_db(data)
    _maintenance_on(data)
    runner, scheduler, jobs = _deferred(data, f"{MONDAY}T08:25")
    assert "ai-list-catchup" not in jobs
    assert (
        " serve catchup_deferred job=ai-list reason=not_done maintenance=on"
        in capsys.readouterr().out
    )


# ai-short (#1231) -------------------------------------------------------------------


def test_ai_short_fires_with_premarket_ai_and_ai_list_each_with_its_own_lock():
    """AC-3: the three 08:21 jobs, each its own lock, log and limit."""

    triggers = serve.triggers(serve_args())
    monday = datetime(2026, 11, 16, tzinfo=TAIPEI)
    week = monday + timedelta(days=7)
    times = fire_times(triggers["ai-short"], monday, week)
    assert [moment.strftime("%a %H:%M") for moment in times] == [
        f"{day} 08:21" for day in ("Mon", "Tue", "Wed", "Thu", "Fri")
    ]
    assert times == fire_times(triggers["ai-list"], monday, week)
    assert times == fire_times(triggers["premarket-ai"], monday, week)
    runner = serve.Serve(serve_args())
    assert runner.backstop("ai-short") == (12 + 5) * 60
    scheduler = runner.scheduler()
    ids = {scheduled.id for scheduled in scheduler.get_jobs()}
    assert {"premarket-ai", "ai-list", "ai-short"} <= ids
    assert scheduler._executors["default"]._pool._max_workers >= 3
    from worker import ai_list, ai_short, job, premarket_ai

    locks = (premarket_ai.LOCK, ai_list.LOCK, ai_short.LOCK)
    assert len(set(locks)) == 3 and set(locks) <= set(job.WRITER_LOCKS)
    assert len({"premarket-ai", ai_list.LOG_PREFIX, ai_short.LOG_PREFIX}) == 3


def test_the_ai_short_command_has_its_own_log_and_no_job_wrapper(tmp_path):
    data = tmp_path / "data"
    runner = serve.Serve(serve_args("--data-dir", str(data)))
    command, environment = runner.command("ai-short", runner.now())
    assert command == [
        sys.executable,
        "-X",
        "utf8",
        "-m",
        "worker.cli",
        "ai-short",
        "--trigger",
        "scheduler",
        "--log-dir",
        str(data / "logs"),
        "--min-free-memory-gb",
        "1",
    ]
    assert environment["STOCK_DB_PATH"] == str(data / "stock.db")
    injected = serve.Serve(
        serve_args(
            "--data-dir",
            str(data),
            "--now",
            "2026-11-16T08:20:50",
            "--claude-cli",
            "/opt/claude",
        )
    )
    argv = injected.command("ai-short", injected.now())[0]
    assert argv[-4:-2] == ["--claude-cli", "/opt/claude"]
    assert argv[-2] == "--now" and argv[-1].startswith("2026-11-16T08:20:5")


def test_premarket_ai_ai_list_and_ai_short_run_at_the_same_time(
    tmp_path, monkeypatch, capsys
):
    """Each child waits for both others' marks: any one waiting on another fails."""

    from apscheduler.triggers.date import DateTrigger

    names = ("premarket-ai", "ai-list", "ai-short")
    marks = tmp_path / "marks"
    marks.mkdir()
    child = (
        "import pathlib, sys, time\n"
        "marks = pathlib.Path(sys.argv[1]); name = sys.argv[2]; others = sys.argv[3:]\n"
        "(marks / name).touch()\n"
        "give_up = time.monotonic() + 30\n"
        "while not all((marks / other).exists() for other in others):\n"
        "    if time.monotonic() > give_up:\n"
        "        sys.exit(3)\n"
        "    time.sleep(0.05)\n"
    )
    at = datetime.now(TAIPEI) + timedelta(seconds=2)
    monkeypatch.setattr(
        serve,
        "triggers",
        lambda args: {
            name: DateTrigger(run_date=at, timezone=TAIPEI) for name in names
        },
    )
    runner = serve.Serve(serve_args("--data-dir", str(tmp_path / "data")))
    monkeypatch.setattr(
        runner,
        "command",
        lambda name, when: (
            [
                sys.executable,
                "-c",
                child,
                str(marks),
                name,
                *(other for other in names if other != name),
            ],
            dict(os.environ),
        ),
    )
    scheduler = runner.scheduler()
    thread = threading.Thread(target=scheduler.start, daemon=True)
    thread.start()
    out = ""
    try:
        give_up = time.monotonic() + 60
        while time.monotonic() < give_up and out.count(" serve end job=") < 3:
            time.sleep(0.1)
            out += capsys.readouterr().out
    finally:
        scheduler.shutdown(wait=True)
        thread.join(timeout=60)
    out += capsys.readouterr().out
    for name in names:
        assert re.search(rf" serve end job={name} pid=\d+ exit=0 ", out), out


def _ai_short_log(data: Path, day: str, *results: str) -> None:
    logs = data / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / f"ai-short-{day.replace('-', '')}.log").write_text(
        "".join(
            f"===== {day}T08:21:00+08:00 start job=ai-short\n--- result {result}\n"
            f"===== {day}T08:22:01+08:00 end exit=0 seconds=61\n"
            for result in results
        ),
        encoding="utf-8",
    )


@pytest.mark.parametrize(
    "results, now, reason",
    [
        ((), f"{MONDAY}T08:25", "not_done"),
        (("status=failed reason=no_short_pool",), f"{MONDAY}T08:30", "not_done"),
        (("status=rejected reason=not_in_pool",), f"{MONDAY}T08:30", "not_done"),
        (("status=done session_date=2026-11-02",), f"{MONDAY}T08:30", None),
        (("status=skipped reason=already_done",), f"{MONDAY}T08:30", None),
        (("status=skipped reason=non_trading_day",), f"{MONDAY}T08:30", None),
        ((), f"{MONDAY}T08:20", None),
        ((), f"{MONDAY}T08:45", None),
        ((), f"{SATURDAY}T08:25", None),
    ],
)
def test_serve_runs_the_missed_ai_short_only_before_0845(
    tmp_path, results, now, reason
):
    data = tmp_path / "data"
    _runs_db(data)
    if results:
        _ai_short_log(data, MONDAY, *results)
    # The other two logs say done: ai-short is caught up on its own log.
    _premarket_log(data, MONDAY, "status=done session_date=2026-11-02")
    _ai_list_log(data, MONDAY, "status=done session_date=2026-11-02")
    runner = serve.Serve(serve_args("--data-dir", str(data), "--now", now))
    jobs = {scheduled.id: scheduled for scheduled in runner.scheduler().get_jobs()}
    assert runner.missed_ai_short() == reason
    assert "premarket-ai-catchup" not in jobs and "ai-list-catchup" not in jobs
    if reason is None:
        assert "ai-short-catchup" not in jobs
    else:
        assert jobs["ai-short-catchup"].args == ("ai-short",)


def test_the_missed_ai_short_waits_for_the_end_of_maintenance(tmp_path, capsys):
    data = tmp_path / "data"
    _runs_db(data)
    _maintenance_on(data)
    runner, scheduler, jobs = _deferred(data, f"{MONDAY}T08:25")
    assert "ai-short-catchup" not in jobs
    assert (
        " serve catchup_deferred job=ai-short reason=not_done maintenance=on"
        in capsys.readouterr().out
    )


# intraday (#801) --------------------------------------------------------------------


def test_intraday_starts_monday_to_friday_at_0859_and_ends_by_1331():
    triggers = serve.triggers(serve_args())
    monday = datetime(2026, 11, 16, tzinfo=TAIPEI)
    week = monday + timedelta(days=7)
    times = fire_times(triggers["intraday"], monday, week)
    assert [moment.strftime("%a %H:%M") for moment in times] == [
        f"{day} 08:59" for day in ("Mon", "Tue", "Wed", "Thu", "Fri")
    ]
    for name in ("daily", "news", "us", "preopen", "notify", "watchdog"):
        other = set(fire_times(triggers[name], monday, week))
        assert not other & set(times), name
    assert intraday.START_TIME == (8, 59)
    assert (intraday.FIRST_POLL, intraday.LAST_POLL, intraday.END_TIME) == (
        (9, 0),
        (13, 30),
        (13, 31),
    )
    # 09:00 to 13:30, one round a minute.
    assert intraday.POLLS_PER_DAY == 4 * 60 + 30 + 1


def test_the_intraday_command_sends_with_its_own_log_and_no_job_wrapper(tmp_path):
    data = tmp_path / "data"
    runner = serve.Serve(serve_args("--data-dir", str(data)))
    command, environment = runner.command("intraday", runner.now())
    assert command == [
        sys.executable,
        "-X",
        "utf8",
        "-m",
        "worker.cli",
        "intraday",
        "--send",
        "--trigger",
        "scheduler",
        "--log-dir",
        str(data / "logs"),
    ]
    assert environment["STOCK_DB_PATH"] == str(data / "stock.db")
    injected = serve.Serve(
        serve_args("--data-dir", str(data), "--now", "2026-11-16T08:58:50")
    )
    argv = injected.command("intraday", injected.now())[0]
    assert argv[-2] == "--now" and argv[-1].startswith("2026-11-16T08:58:5")
    # 08:59 to past 13:31, then serve's 5 minutes: the run ends itself long before.
    assert runner.backstop("intraday") == (280 + 5) * 60
    start = datetime(2026, 11, 16, 8, 59, tzinfo=TAIPEI)
    end = datetime(2026, 11, 16, 13, 31, tzinfo=TAIPEI)
    assert start + timedelta(minutes=intraday.TIME_LIMIT_MINUTES) > end


def _intraday_log(data: Path, day: str, *results: str) -> None:
    logs = data / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / f"intraday-{day.replace('-', '')}.log").write_text(
        "".join(
            f"===== {day}T08:59:00+08:00 start job=intraday\n--- result {result}\n"
            f"===== {day}T13:30:01+08:00 end exit=0 seconds=16261\n"
            for result in results
        ),
        encoding="utf-8",
    )


@pytest.mark.parametrize(
    "results, now, reason",
    [
        # Recreated during the session: the rest of it, at once.
        ((), f"{MONDAY}T10:30", "not_running"),
        ((), f"{MONDAY}T08:59", "not_running"),
        (
            ("status=failed reason=error:OperationalError",),
            f"{MONDAY}T10:00",
            "not_running",
        ),
        # A key set later the same morning (the scheduler recreated with it).
        (
            ("status=not_configured missing=FUGLE_API_KEY",),
            f"{MONDAY}T09:40",
            "not_running",
        ),
        # The day is done.
        (
            ("status=finished polls=271 ok_polls=271 events=3 symbols=13",),
            f"{MONDAY}T13:00",
            None,
        ),
        (("status=stopped reason=key_invalid code=401",), f"{MONDAY}T10:00", None),
        (("status=skipped reason=non_trading_day",), f"{MONDAY}T10:00", None),
        (("status=skipped reason=no_targets",), f"{MONDAY}T10:00", None),
        # Before 08:59, from 13:30 on, or a weekend.
        ((), f"{MONDAY}T08:58", None),
        ((), f"{MONDAY}T13:30", None),
        ((), f"{SATURDAY}T10:00", None),
    ],
)
def test_serve_starts_the_missed_intraday_alerts_at_start(
    tmp_path, results, now, reason
):
    data = tmp_path / "data"
    _runs_db(data)
    if results:
        _intraday_log(data, MONDAY, *results)
    runner = serve.Serve(serve_args("--data-dir", str(data), "--now", now))
    jobs = {scheduled.id: scheduled for scheduled in runner.scheduler().get_jobs()}
    assert runner.missed_intraday() == reason
    if reason is None:
        assert "intraday-catchup" not in jobs
    else:
        assert jobs["intraday-catchup"].args == ("intraday",)


def test_a_volume_without_a_database_starts_no_intraday_alerts(tmp_path):
    runner = serve.Serve(
        serve_args("--data-dir", str(tmp_path / "data"), "--now", f"{MONDAY}T10:00")
    )
    assert runner.missed_intraday() is None


def test_the_missed_intraday_alerts_run_in_maintenance_mode_too(tmp_path, capsys):
    """They write no database (#801 decision 6906133359): no deferral."""

    data = tmp_path / "data"
    _runs_db(data)
    _maintenance_on(data)
    runner, scheduler, jobs = _deferred(data, f"{MONDAY}T10:00")
    assert "intraday-catchup" in jobs
    out = capsys.readouterr().out
    assert " serve catchup job=intraday reason=not_running" in out
    assert "catchup_deferred job=intraday" not in out


def test_the_env_example_lists_the_fugle_key_empty():
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert re.search(r"^FUGLE_API_KEY=$", text, re.M)
    assert "docs/DATA_SOURCES.md" in text


def test_the_telegram_variables_reach_the_scheduler_through_env_file_only():
    """#728 decision 6881879639 (5): compose's environment would win over env_file, so a
    `TELEGRAM_BOT_TOKEN: ${TELEGRAM_BOT_TOKEN:-}` there would blank the env file's value
    whenever the shell or STOCK_ENV_FILE does not carry it."""

    text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    for line in text.splitlines():
        if "TELEGRAM_" in line:
            assert line.lstrip().startswith("#"), line
    backend = text.split("x-backend: &backend\n", 1)[1].split("\n\n", 1)[0]
    assert "env_file:\n    - path: ${STOCK_ENV_FILE:-.env}" in backend
    scheduler = text.split("\n  scheduler:\n", 1)[1].split("\nvolumes:\n", 1)[0]
    assert "    <<: *backend\n" in scheduler
    # The scheduler keeps the base's env_file: no env_file or TELEGRAM_ key of its own.
    assert not any(
        line.strip().startswith("env_file") for line in scheduler.splitlines()
    )


def test_the_env_example_lists_the_telegram_variables_empty():
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    for name in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
        assert re.search(rf"^{name}=$", text, re.M), name
    assert "docs/ops/SETUP.md" in text
    # Nothing that looks like a real token (digits, a colon and 35 characters).
    assert not re.search(r"\d{6,}:[A-Za-z0-9_-]{20,}", text)


# night (#1040) ----------------------------------------------------------------------

NIGHT_DAY = "2026-11-24"  # a Tuesday


def test_night_fires_monday_to_friday_at_0815_before_preopen():
    triggers = serve.triggers(serve_args())
    monday = datetime(2026, 11, 23, tzinfo=TAIPEI)
    week = monday + timedelta(days=7)
    times = fire_times(triggers["night"], monday, week)
    assert [moment.strftime("%a %H:%M") for moment in times] == [
        f"{day} 08:15" for day in ("Mon", "Tue", "Wed", "Thu", "Fri")
    ]
    # The watchdog also runs at :15; it only reads the logs.
    for name in ("daily", "news", "us", "preopen", "notify"):
        assert not set(fire_times(triggers[name], monday, week)) & set(times), name
    assert serve.NIGHT_WINDOW == ((8, 15), (8, 21))


def test_the_night_command_is_job_night_with_news_memory_threshold(tmp_path):
    data = tmp_path / "data"
    runner = serve.Serve(serve_args("--data-dir", str(data)))
    command, _ = runner.command("night", runner.now())
    assert command == [
        sys.executable,
        "-X",
        "utf8",
        "-m",
        "worker.cli",
        "job",
        "night",
        "--trigger",
        "scheduler",
        "--data-dir",
        str(data),
        "--log-dir",
        str(data / "logs"),
        "--min-free-memory-gb",
        f"{serve.NEWS_MIN_FREE_MEMORY_GB:g}",
    ]
    switched = serve.Serve(
        serve_args(
            "--data-dir",
            str(data),
            "--night-time-limit-minutes",
            "2",
            "--now",
            f"{NIGHT_DAY}T08:15:00",
        )
    )
    argv = switched.command("night", switched.now())[0]
    assert argv[-4:] == ["--time-limit-minutes", "2", "--date", NIGHT_DAY]
    assert runner.backstop("night") == (job.TIME_LIMIT_MINUTES["night"] + 5) * 60


@pytest.mark.parametrize(
    "now, runs", [("08:21:00", False), ("09:40:00", False), ("08:20:30", True)]
)
def test_a_night_trigger_fired_past_0821_runs_nothing(tmp_path, capsys, now, runs):
    runner = serve.Serve(
        serve_args("--data-dir", str(tmp_path), "--now", f"{NIGHT_DAY}T{now}")
    )
    started = []

    class Tree:
        def start(self, argv, **_kwargs):
            started.append(argv)
            raise RuntimeError("started")

    runner.tree = Tree()
    if runs:
        with pytest.raises(RuntimeError, match="started"):
            runner.fire("night")
        assert started and started[0][5:7] == ["job", "night"]
    else:
        assert runner.fire("night") is None
        assert not started
        assert " serve skipped job=night reason=too_late" in capsys.readouterr().out


def _night_runs_db(data: Path, *rows: tuple[str, str]) -> None:
    _runs_db(data)
    with sqlite3.connect(data / "stock.db") as conn:
        conn.execute(
            "CREATE TABLE ingestion_runs (id INTEGER PRIMARY KEY, run_type TEXT, "
            "run_date DATE, status TEXT)"
        )
        conn.executemany(
            "INSERT INTO ingestion_runs (run_type, run_date, status) "
            "VALUES ('futures_night_collect', ?, ?)",
            rows,
        )
        conn.execute(
            "INSERT INTO ingestion_runs (run_type, run_date, status) "
            "VALUES ('us_index_collect', ?, 'success')",
            (NIGHT_DAY,),
        )
    conn.close()


@pytest.mark.parametrize(
    "rows, now, reason",
    [
        ((), f"{NIGHT_DAY}T08:16", "not_complete"),
        (((NIGHT_DAY, "failed"),), f"{NIGHT_DAY}T08:20", "not_complete"),
        (((NIGHT_DAY, "partial"),), f"{NIGHT_DAY}T08:17", "not_complete"),
        (((NIGHT_DAY, "skipped"),), f"{NIGHT_DAY}T08:17", "not_complete"),
        ((("2026-11-23", "success"),), f"{NIGHT_DAY}T08:16", "not_complete"),
        (((NIGHT_DAY, "success"),), f"{NIGHT_DAY}T08:16", None),
        (((NIGHT_DAY, "already_complete"),), f"{NIGHT_DAY}T08:16", None),
        (((NIGHT_DAY, "non_trading_day"),), f"{NIGHT_DAY}T08:16", None),
        # Outside 08:15 to 08:21, or a weekend: never at start.
        ((), f"{NIGHT_DAY}T08:14", None),
        ((), f"{NIGHT_DAY}T08:21", None),
        ((), f"{NIGHT_DAY}T10:00", None),
        ((), "2026-11-28T08:16", None),
    ],
)
def test_serve_reads_the_missed_night_only_inside_the_window(
    tmp_path, rows, now, reason
):
    data = tmp_path / "data"
    _night_runs_db(data, *rows)
    runner = serve.Serve(serve_args("--data-dir", str(data), "--now", now))
    jobs = {scheduled.id: scheduled for scheduled in runner.scheduler().get_jobs()}
    assert runner.missed_night() == reason
    if reason is None:
        assert "night-catchup" not in jobs
    else:
        assert jobs["night-catchup"].args == ("night",)


def test_the_missed_night_waits_for_the_end_of_maintenance(tmp_path, capsys):
    data = tmp_path / "data"
    _night_runs_db(data)
    marker = _maintenance_on(data)
    runner, scheduler, jobs = _deferred(data, f"{NIGHT_DAY}T08:16")
    assert "night-catchup" not in jobs
    assert " serve catchup_deferred job=night reason=not_complete maintenance=on" in (
        capsys.readouterr().out
    )
    marker.unlink()
    runner.watch_maintenance()
    assert {s.id: s for s in scheduler.get_jobs()}["night-catchup"].args == ("night",)


def test_the_night_constants_are_the_workers():
    from worker import futures_history

    assert serve.NIGHT_RUN_TYPE == futures_history.NIGHT_RUN_TYPE
    assert serve.NIGHT_COMPLETE_STATUSES == futures_history.NIGHT_COMPLETE_STATUSES


@pytest.mark.parametrize(
    "name", ["daily", "news", "premarket-ai", "ai-list", "ai-short"]
)
def test_codex_serve_cli_override(tmp_path, monkeypatch, name):
    monkeypatch.setattr(serve.agent, "PROVIDER", "codex")
    args = serve_args("--data-dir", str(tmp_path), "--llm-cli", "/opt/bin/codex")
    runner = serve.Serve(args)
    argv, _ = runner.command(name, runner.now())
    assert argv[argv.index("--codex-cli") + 1] == "/opt/bin/codex"
    assert "--claude-cli" not in argv
    with pytest.raises(SystemExit):
        serve_args("--claude-cli", "/opt/claude")


# statements (#1643 decision 7839459258) ------------------------------------------------


def test_the_statements_trigger_fires_every_day_at_0910():
    triggers = serve.triggers(serve_args())
    monday = datetime(2026, 11, 30, tzinfo=TAIPEI)
    fired = fire_times(triggers["statements"], monday, monday + timedelta(days=7))

    # Weekends too: the MOPS pages answer on any day.
    assert [moment.strftime("%a %H:%M") for moment in fired] == [
        f"{day} 09:10" for day in ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
    ]
    moved = serve.triggers(serve_args("--statements-time", "13:20"))["statements"]
    assert [
        t.strftime("%H:%M")
        for t in fire_times(moved, monday, monday + timedelta(days=1))
    ] == ["13:20"]


@pytest.mark.parametrize("value", ["09:10,13:10", "9", "25:00"])
def test_the_statements_time_is_one_time_of_day(value):
    assert "--statements-time" in serve.argument_problem(
        serve_args("--statements-time", value)
    )


def test_the_statements_command_is_job_statements(tmp_path):
    data = tmp_path / "data"
    runner = serve.Serve(serve_args("--data-dir", str(data)))
    command, _ = runner.command("statements", runner.now())
    assert command == [
        sys.executable,
        "-X",
        "utf8",
        "-m",
        "worker.cli",
        "job",
        "statements",
        "--trigger",
        "scheduler",
        "--data-dir",
        str(data),
        "--log-dir",
        str(data / "logs"),
        "--min-free-memory-gb",
        f"{serve.NEWS_MIN_FREE_MEMORY_GB:g}",
    ]
    switched = serve.Serve(
        serve_args(
            "--data-dir",
            str(data),
            "--statements-time-limit-minutes",
            "30",
            "--now",
            "2026-12-01T09:10:00",
        )
    )
    argv = switched.command("statements", switched.now())[0]
    assert argv[-4:] == ["--time-limit-minutes", "30", "--date", "2026-12-01"]
    assert (
        runner.backstop("statements") == (job.TIME_LIMIT_MINUTES["statements"] + 5) * 60
    )
    assert job.JOB_COMMANDS["statements"] == ["quarterly-statements", "season"]


def test_perf_rollup_fires_every_day_at_0510_with_its_own_command(tmp_path):
    """#1668: the rollup of the API's timing lines, every day (weekends have traffic too)."""

    args = serve_args("--data-dir", str(tmp_path / "data"))
    monday = datetime(2026, 10, 19, tzinfo=TAIPEI)
    fired = fire_times(
        serve.triggers(args)["perf-rollup"], monday, monday + timedelta(days=7)
    )
    assert [moment.strftime("%a %H:%M") for moment in fired] == [
        f"{day} 05:10" for day in ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
    ]
    runner = serve.Serve(args)
    argv, environment = runner.command("perf-rollup", monday)
    assert argv[-4:] == ["worker.cli", "perf-rollup", "--trigger", "scheduler"]
    assert environment["STOCK_DATA_DIR"] == str(tmp_path / "data")
    assert runner.backstop("perf-rollup") == (10 + serve.BACKSTOP_MINUTES) * 60
    injected = serve.Serve(
        serve_args("--data-dir", str(tmp_path / "data"), "--now", "2026-10-21T05:10")
    )
    argv, _ = injected.command(
        "perf-rollup", datetime(2026, 10, 21, 5, 10, tzinfo=TAIPEI)
    )
    assert argv[-2:] == ["--today", "2026-10-21"]


# adr (#1792) ------------------------------------------------------------------------


def test_adr_fires_monday_to_friday_at_0811_and_is_gone_before_the_ai_jobs():
    triggers = serve.triggers(serve_args())
    monday = datetime(2026, 12, 28, tzinfo=TAIPEI)
    week = monday + timedelta(days=7)
    times = fire_times(triggers["adr"], monday, week)
    assert [moment.strftime("%a %H:%M") for moment in times] == [
        f"{day} 08:11" for day in ("Mon", "Tue", "Wed", "Thu", "Fri")
    ]
    runner = serve.Serve(serve_args())
    assert runner.backstop("adr") == (3 + 5) * 60
    last = times[0] + timedelta(seconds=runner.backstop("adr"))
    assert last < fire_times(triggers["ai-list"], monday, week)[0]
    # The indexes' times are as they were: the running lists' input does not change.
    assert [t.strftime("%H:%M") for t in fire_times(triggers["us"], times[1], week)][
        :3
    ] == ["08:30", "09:30", "07:30"]


def test_the_adr_window_ends_where_the_worker_stops_asking():
    from worker import us_adr_bars

    last = us_adr_bars.LAST_REQUEST
    assert serve.ADR_WINDOW[1] == (last.hour, last.minute)


def test_the_adr_command_is_the_jobs_with_its_own_threshold(tmp_path):
    data = tmp_path / "data"
    runner = serve.Serve(serve_args("--data-dir", str(data)))
    command, _ = runner.command("adr", runner.now())
    assert command[command.index("job") :] == [
        "job",
        "adr",
        "--trigger",
        "scheduler",
        "--data-dir",
        str(data),
        "--log-dir",
        str(data / "logs"),
        "--min-free-memory-gb",
        "1",
    ]


@pytest.mark.parametrize("at", ["08:10", "08:14", "08:40"])
def test_an_adr_trigger_fired_outside_its_window_is_skipped(
    tmp_path, monkeypatch, capsys, at
):
    runner = serve.Serve(
        serve_args("--data-dir", str(tmp_path / "data"), "--now", f"2026-12-28T{at}")
    )
    monkeypatch.setattr(
        runner.tree, "start", lambda *a, **k: pytest.fail("the job was started")
    )
    assert runner.fire("adr") is None
    assert f" serve skipped job=adr reason=too_late at={at}" in capsys.readouterr().out


def test_no_adr_run_is_caught_up_at_start(tmp_path):
    data = tmp_path / "data"
    _runs_db(data)
    runner = serve.Serve(
        serve_args("--data-dir", str(data), "--now", "2026-12-28T08:12")
    )
    assert "adr-catchup" not in {job.id for job in runner.scheduler().get_jobs()}
