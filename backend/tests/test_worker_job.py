"""The scheduled job ``python -m worker.cli job daily|news`` (backend/worker/job.py, #313).

Most tests run the real job.py in a project tree of its own under tmp_path: a copy
of job.py next to a fake ``worker.cli`` whose ``job`` command runs that copy and
whose steps (daily, news, news-llm) are scripted through environment variables.
The job finds its checkout from its own location, so the git dir it inspects and
the PYTHONPATH it gives the worker are the tree's, never the real checkout's (the
lesson of #207). No worker, database, network or Claude call is involved there.

The fixture-database test runs the real worker on tools/verify/fixture_db.py with
the outside-facing steps faked (job_daily_child.py) and the job in this process.

Process trees: a job killed with SIGKILL must take its worker with it, so the
next run finds the run row's PID dead (schedule_runs._pid_alive) and the lock
free.

The job runs on Linux only (the backend image, #333): elsewhere every test but
the refusal is skipped; run them in the image (``docker run --rm <image> pytest
backend/tests``).
"""

from __future__ import annotations

import argparse
import ast
import gzip
import io
import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
import tokenize
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

import worker.job as job
from worker.schedule_runs import _pid_alive

ON_LINUX = sys.platform.startswith("linux")
linux_only = pytest.mark.skipif(
    not ON_LINUX, reason="worker.job runs on Linux only (#333)"
)
ROOT = Path(__file__).resolve().parents[2]
JOB_SOURCE = ROOT / "backend" / "worker" / "job.py"
# wrapper_daily.txt, wrapper_news.txt: what the PowerShell wrapper before #313
# (tools/Invoke-WorkerJob.ps1 at 58dadca) wrote with the old fake python of
# test_worker_job_scripts.py (removed in #333): one daily run, three news runs with news-llm exit 1.
# Stored with LF and the data directory shortened; written back with CRLF.
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "worker_job"

FAKE_CLI = r'''"""Fake worker.cli of tests/test_worker_job.py: `job` is the real job.py."""
import argparse
import json
import os
import sys
import time
from pathlib import Path


def main():
    argv = sys.argv[1:]
    if argv[:1] == ["job"]:
        from worker import job

        with open(os.environ["FAKE_LOG"] + ".jobs", "a", encoding="utf-8") as jobs:
            jobs.write(f"{os.getpid()}\n")
        parser = argparse.ArgumentParser(prog="worker.cli")
        job.add_arguments(parser.add_subparsers(dest="command").add_parser("job"))
        args = parser.parse_args(argv)
        problem = job.argument_problem(args)
        if problem:
            parser.error(problem)
        sys.exit(job.run(args))
    step = argv[0]
    names = ("STOCK_DATA_DIR", "STOCK_DB_PATH", "STOCK_RAW_DIR", "STOCK_CLAUDE_CLI", "STOCK_CODEX_CLI",
             "PYTHONPATH", "PYTHONIOENCODING", "STOCK_JOB_LOCK")
    record = {"step": step, "argv": argv, "pid": os.getpid(), "ppid": os.getppid(),
              "cwd": os.getcwd(), "utf8": sys.flags.utf8_mode,
              "env": {name: os.environ.get(name) for name in names}}
    with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as log:
        log.write(json.dumps(record) + "\n")
    key = step.upper().replace("-", "_")
    release = os.environ.get(f"FAKE_{key}_UNTIL")
    deadline = time.monotonic() + float(os.environ.get(f"FAKE_{key}_SLEEP", "0"))
    while time.monotonic() < deadline and not (release and Path(release).exists()):
        time.sleep(0.05)
    print(json.dumps({"status": "success", "step": step, "note": "日誌"}, ensure_ascii=False))
    if step != "daily":
        print(f"{step}-stderr-line", file=sys.stderr)
    sys.exit(int(os.environ.get(f"FAKE_{key}_EXIT", "0")))


main()
'''

# git on PATH for the job: records each call, so a test can assert there is none.
FAKE_GIT = r"""import json, os, sys

with open(os.environ["FAKE_GIT_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps(sys.argv[1:]) + "\n")
sys.exit(128)
"""
IMAGE = "stock-lab-backend:v1.1.0"
GIT_HEAD = "c" * 40
# What the deployed image carries (backend/Dockerfile, tools/ops/deploy.sh, #340).
IMAGE_ENV = {"STOCK_IMAGE_TAG": IMAGE, "STOCK_GIT_HEAD": GIT_HEAD}


def fake_git(directory: Path) -> dict[str, str]:
    """The environment that puts the recording git first on PATH (calls in git.jsonl)."""

    script = directory / "fake_git.py"
    script.write_text(FAKE_GIT, encoding="utf-8")
    launcher = directory / "git"
    launcher.write_text(
        f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8"
    )
    launcher.chmod(0o755)
    return {
        "PATH": f"{directory}{os.pathsep}{os.environ.get('PATH', '')}",
        "FAKE_GIT_LOG": str(directory / "git.jsonl"),
    }


def git_calls(directory: Path) -> list[list[str]]:
    path = directory / "git.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


END_LINE = r"^===== (\S+) end exit=(\d+) seconds=\d+(?: news_llm_exit=(\S+))?\r?$"
SKIPPED_LINE = r"^===== skipped reason=(\w+) \((.*)\)\r?$"


class Tree:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.project = root / "project"
        self.backend = self.project / "backend"
        worker = self.backend / "worker"
        worker.mkdir(parents=True)
        (worker / "__init__.py").write_text("", encoding="utf-8")
        shutil.copyfile(JOB_SOURCE, worker / "job.py")
        shutil.copyfile(
            JOB_SOURCE.with_name("agent_provider.py"), worker / "agent_provider.py"
        )
        (worker / "cli.py").write_text(FAKE_CLI, encoding="utf-8")
        self.git_dir = self.project / ".git"
        self.git_dir.mkdir()
        self.data = root / "data"
        self.logs = self.data / "logs"
        self.calls_file = root / "calls.jsonl"

    def environment(self, extra_env=None, **fake) -> dict[str, str]:
        env = {**os.environ, "FAKE_LOG": str(self.calls_file)}
        for name in (
            "STOCK_CLAUDE_CLI",
            "PYTHONPATH",
            "STOCK_DATA_DIR",
            "STOCK_IMAGE_TAG",
            "STOCK_GIT_HEAD",
        ):
            env.pop(name, None)
        # Inherited from a job of the caller's, it must not reach the worker.
        env["STOCK_JOB_LOCK"] = "/inherited/daily.lock"
        env.update({f"FAKE_{key.upper()}": str(value) for key, value in fake.items()})
        env.update(extra_env or {})
        return env

    def command(self, name: str, *args: str) -> list[str]:
        return [
            sys.executable,
            "-m",
            "worker.cli",
            "job",
            name,
            "--data-dir",
            str(self.data),
            "--min-free-memory-gb",
            "0",
            *args,
        ]

    def start(self, name: str, *args: str, **fake) -> subprocess.Popen:
        return subprocess.Popen(
            self.command(name, *args),
            cwd=self.backend,
            env=self.environment(**fake),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
        )

    def run(self, name: str, *args: str, extra_env=None, **fake) -> SimpleNamespace:
        completed = subprocess.run(
            self.command(name, *args),
            cwd=self.backend,
            env=self.environment(extra_env, **fake),
            capture_output=True,
            text=True,
            errors="replace",
            timeout=120,
            check=False,
        )
        return SimpleNamespace(
            code=completed.returncode,
            stdout=completed.stdout,
            stderr=completed.stderr,
            log=self.log(name),
            calls=self.calls(),
        )

    def log(self, name: str) -> str:
        return "".join(
            path.read_bytes().decode("utf-8")
            for path in sorted(self.logs.glob(f"{name}-*.log"))
        )

    def calls(self) -> list[dict]:
        if not self.calls_file.exists():
            return []
        return [
            json.loads(line)
            for line in self.calls_file.read_text(encoding="utf-8").splitlines()
        ]

    def job_pids(self) -> list[int]:
        """The job processes (the interpreters running job.py), in start order."""

        path = Path(str(self.calls_file) + ".jobs")
        if not path.exists():
            return []
        return [int(line) for line in path.read_text(encoding="utf-8").split()]

    def steps(self) -> list[str]:
        return [call["step"] for call in self.calls()]

    def wait_for_call(self, count: int, timeout: float = 60) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            calls = self.calls()
            if len(calls) >= count:
                return calls[count - 1]
            time.sleep(0.05)
        raise AssertionError(f"no worker call #{count} within {timeout} s")


@pytest.fixture
def tree(tmp_path) -> Tree:
    if not ON_LINUX:
        pytest.skip("worker.job runs on Linux only (#333)")
    return Tree(tmp_path)


def end_line(log: str):
    return re.findall(END_LINE, log, re.MULTILINE)


def skipped_line(log: str):
    return re.search(SKIPPED_LINE, log, re.MULTILINE)


def force_kill(pid: int) -> None:
    os.kill(pid, signal.SIGKILL)


def wait_dead(pid: int, timeout: float = 15) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(0.1)
    return False


# Log layout and exit codes (docs/ops/SCHEDULING.md 日誌與 run 記錄) ---------------------------------


def test_daily_log_layout(tree):
    result = tree.run("daily", "--trigger", "manual", "--date", "2026-10-16")
    assert result.code == 0, result.stderr
    assert tree.steps() == ["daily"]
    lines = result.log.splitlines()
    assert re.fullmatch(
        r"===== \S+\+08:00 start job=daily trigger=manual date=2026-10-16"
        r" force=False db=.+stock\.db free_mb=\d+",
        lines[0],
    )
    # Not in an image: no STOCK_IMAGE_TAG or STOCK_GIT_HEAD, and git is never asked.
    assert lines[1] == "--- version image=unknown head=unknown"
    assert lines[2] == "--- stdout"
    assert '"note": "日誌"' in result.log
    assert "--- stderr" not in result.log and "news-llm" not in result.log
    assert [groups[1:] for groups in end_line(result.log)] == [("0", "")]
    assert result.stdout.startswith("daily exit=0 log=")
    call = tree.calls()[0]
    assert call["argv"] == ["daily", "--trigger", "manual", "--date", "2026-10-16"]
    assert call["utf8"] == 1 and call["cwd"] == str(tree.project)
    assert call["env"]["PYTHONPATH"] == str(tree.backend)
    assert call["env"]["STOCK_DATA_DIR"] == str(tree.data)
    assert call["env"]["STOCK_DB_PATH"] == str(tree.data / "stock.db")
    assert call["env"]["STOCK_RAW_DIR"] == str(tree.data / "raw")
    assert call["env"]["PYTHONIOENCODING"] == "utf-8"
    assert call["env"]["STOCK_CLAUDE_CLI"] is None


@pytest.mark.parametrize("code", [1, 2])
def test_the_daily_exit_code_is_the_worker_exit_code(tree, code):
    result = tree.run("daily", "--force", daily_exit=code)
    assert result.code == code
    assert "--force" in tree.calls()[0]["argv"]
    assert end_line(result.log)[0][1] == str(code)


def test_news_job_runs_news_llm_after_news_with_separate_sections(tree):
    result = tree.run("news", "--claude-cli", r"C:\tools\claude.exe", news_llm_exit=1)
    assert tree.steps() == ["news", "news-llm"]
    log = result.log
    positions = [
        log.index(marker)
        for marker in (
            "--- news stdout",
            "--- news stderr",
            "--- news end exit=0",
            "--- news-llm start claude_cli=C:\\tools\\claude.exe",
            "--- news-llm stdout",
            "--- news-llm stderr",
            "--- news-llm end exit=1",
        )
    ]
    assert positions == sorted(positions)
    assert log.index("news-stderr-line") < log.index("--- news-llm start")
    assert log.index("news-llm-stderr-line") > log.index("--- news-llm start")
    assert " news_llm=on" in log.splitlines()[0]
    # news-llm failing leaves the job's own exit code alone.
    assert result.code == 0
    assert [groups[1:] for groups in end_line(log)] == [("0", "1")]
    assert "news exit=0 news_llm_exit=1 log=" in result.stdout
    news_call, llm_call = tree.calls()
    assert news_call["env"]["STOCK_CLAUDE_CLI"] == r"C:\tools\claude.exe"
    assert llm_call["env"]["STOCK_CLAUDE_CLI"] == r"C:\tools\claude.exe"


def test_news_failure_still_runs_news_llm_and_keeps_the_job_exit_code(tree):
    result = tree.run("news", news_exit=1)
    assert tree.steps() == ["news", "news-llm"]
    assert result.code == 1
    assert "--- news end exit=1" in result.log
    assert "--- news-llm end exit=0" in result.log
    assert [groups[1:] for groups in end_line(result.log)] == [("1", "0")]


def test_news_llm_gets_no_date(tree):
    tree.run("news", "--date", "2026-10-16")
    news_call, llm_call = tree.calls()
    assert news_call["argv"] == ["news", "--date", "2026-10-16"]
    assert llm_call["argv"] == ["news-llm"]


def test_without_a_configured_path_the_worker_falls_back_to_path(tree):
    result = tree.run("news")
    assert tree.calls()[1]["env"]["STOCK_CLAUDE_CLI"] is None
    assert "--- news-llm start claude_cli=claude (PATH)" in result.log


def test_news_llm_can_be_switched_off(tree):
    result = tree.run("news", "--skip-news-llm")
    assert tree.steps() == ["news"]
    assert " news_llm=off" in result.log.splitlines()[0]
    assert "--- news-llm" not in result.log
    assert [groups[1:] for groups in end_line(result.log)] == [("0", "disabled")]


@pytest.mark.parametrize(
    "job_name, option, message",
    [
        ("daily", "--skip-news-llm", "--skip-news-llm applies only to the news job"),
        (
            "news",
            "--force",
            "--force applies only to the daily, us, adr and night jobs",
        ),
        ("us", "--skip-news-llm", "--skip-news-llm applies only to the news job"),
    ],
)
def test_options_of_the_other_job_are_refused(tree, job_name, option, message):
    result = tree.run(job_name, option)
    assert result.code == 2 and tree.steps() == []
    assert message in result.stderr
    assert not tree.logs.exists() or result.log == ""


# Checks before the run --------------------------------------------------------


def test_low_memory_skips_news_without_running_a_step(tree):
    result = tree.run("news", "--min-free-memory-gb", "1024")
    assert tree.steps() == [] and result.code == 0
    skipped = skipped_line(result.log)
    assert skipped.group(1) == "low_memory"
    assert "min_free_mb=1048576" in skipped.group(2)
    assert [groups[1:] for groups in end_line(result.log)] == [("0", "not_run")]


def test_low_memory_daily_runs_the_cli_to_record_the_skip(tree):
    result = tree.run("daily", "--min-free-memory-gb", "1024")
    assert result.code == 0
    assert tree.calls()[0]["argv"] == [
        "daily",
        "--trigger",
        "scheduler",
        "--skip-reason",
        "low_memory",
    ]


def _run_without_a_memory_option(tmp_path, monkeypatch, name, free_mb):
    """The job in this process with ``--min-free-memory-gb`` left out.

    The free memory is injected, never the host's (``/proc/meminfo``), and the
    worker is not started: ``step`` records the arguments it would get.
    """

    monkeypatch.setattr(job, "free_memory_mb", lambda: free_mb)
    monkeypatch.setattr(job, "git_dir", lambda root: None)
    steps: list[list[str]] = []

    def step(self, step_name, step_args):
        steps.append(step_args)
        return 0

    monkeypatch.setattr(job._Job, "step", step)
    parser = argparse.ArgumentParser(prog="worker.cli")
    job.add_arguments(parser.add_subparsers(dest="command").add_parser("job"))
    args = parser.parse_args(
        ["job", name, "--trigger", "manual", "--data-dir", str(tmp_path / "data")]
    )
    runner = job._Job(args)
    code, _ = runner.run()
    assert code == 0
    return args, runner.log_path.read_text(encoding="utf-8"), steps


def test_the_memory_threshold_defaults_to_2_gb_the_scheduled_daily_one():
    """#574: 8 GB was above the Docker VM's whole memory (about 8.1 GB), so a manual
    ``job daily`` without the option was always skipped as ``low_memory``."""

    parser = argparse.ArgumentParser(prog="worker.cli")
    job_parser = parser.add_subparsers(dest="command").add_parser("job")
    job.add_arguments(job_parser)
    args = parser.parse_args(["job", "daily"])
    assert job.DEFAULT_MIN_FREE_MEMORY_GB == 2.0
    assert args.min_free_memory_gb == 2.0
    # argparse wraps the help text at the terminal width: compare without line breaks.
    assert "（預設 2）" in " ".join(job_parser.format_help().split())


@linux_only
@pytest.mark.parametrize("name", ["daily", "news", "us"])
def test_without_the_memory_option_1_5_gb_free_is_low_memory(
    tmp_path, monkeypatch, name
):
    _, log, steps = _run_without_a_memory_option(tmp_path, monkeypatch, name, 1536)
    skipped = skipped_line(log)
    assert skipped.group(1) == "low_memory"
    assert "min_free_mb=2048" in skipped.group(2)
    # daily and us run their worker command to record the skip, news runs nothing.
    if name == "news":
        assert steps == []
    else:
        assert steps[0][-2:] == ["--skip-reason", "low_memory"]


@linux_only
@pytest.mark.parametrize("name", ["daily", "news", "us"])
def test_without_the_memory_option_3_gb_free_runs_the_job(tmp_path, monkeypatch, name):
    _, log, steps = _run_without_a_memory_option(tmp_path, monkeypatch, name, 3072)
    assert skipped_line(log) is None
    assert "--skip-reason" not in steps[0]
    assert steps[0][: len(job.JOB_COMMANDS[name])] == job.JOB_COMMANDS[name]


@pytest.mark.parametrize("linked", [False, True], ids=["git-dir", "linked-worktree"])
@pytest.mark.parametrize("marker", ["MERGE_HEAD", "index.lock"])
def test_a_git_operation_in_progress_skips_the_job(tree, marker, linked):
    target = tree.git_dir
    if linked:
        target = tree.root / "linked-git-dir"
        target.mkdir()
        shutil.rmtree(tree.git_dir)
        tree.git_dir.write_text(f"gitdir: {target.as_posix()}\n", encoding="utf-8")
    (target / marker).touch()
    result = tree.run("news")
    assert tree.steps() == [] and result.code == 0
    skipped = skipped_line(result.log)
    assert skipped.group(1) == "git_busy"
    # The marker that counted is the tree's own, not the real checkout's.
    assert Path(skipped.group(2).split("git_dir=", 1)[1]) == target
    daily = tree.run("daily")
    assert daily.calls[0]["argv"][-2:] == ["--skip-reason", "git_busy"]


def test_a_clean_git_dir_does_not_block_the_job(tree):
    result = tree.run("news")
    assert tree.steps() == ["news", "news-llm"]
    assert skipped_line(result.log) is None


# The deployed version, never pulled (#314 AC-2, #340) ---------------------------


@pytest.mark.parametrize("job_name", ["daily", "news"])
def test_the_job_never_pulls_and_logs_the_image_it_runs(tree, job_name):
    # --git-pull: what a task registered before #314 still passes.
    env = {**fake_git(tree.root), **IMAGE_ENV}
    result = tree.run(job_name, "--git-pull", extra_env=env)
    assert result.code == 0, result.stderr
    # The image names the version (#340): git is not run at all.
    assert git_calls(tree.root) == []
    assert f"--- version image={IMAGE} head={GIT_HEAD}" in result.log
    assert "--git-pull ignored" in result.log
    if job_name == "daily":
        # daily reads the same two from its environment (schedule_runs.runtime).
        assert tree.calls()[0]["argv"] == ["daily", "--trigger", "scheduler"]


def test_a_skipped_daily_passes_only_its_reason(tree):
    (tree.git_dir / "index.lock").touch()
    tree.run("daily", extra_env=IMAGE_ENV)
    assert tree.calls()[0]["argv"] == [
        "daily",
        "--trigger",
        "scheduler",
        "--skip-reason",
        "git_busy",
    ]


# One job of each kind at a time (AC-3) ---------------------------------------


def test_a_second_daily_job_records_already_running(tree):
    release = tree.root / "release"
    first = tree.start("daily", daily_until=release, daily_sleep=90)
    try:
        tree.wait_for_call(1)
        # No fake sleep for the second: its worker call is the skip record, which would wait
        # for the release the finally below makes, 90 seconds in vain (#746).
        second = tree.run("daily")
        assert second.code == 0, second.stderr
        assert tree.calls()[1]["argv"][-2:] == ["--skip-reason", "already_running"]
        # Only the worker of the job holding the lock is told its path (#336).
        lock = str(job.lock_path(tree.data, "daily"))
        assert [call["env"]["STOCK_JOB_LOCK"] for call in tree.calls()] == [lock, None]
        skipped = skipped_line(second.log)
        assert skipped.group(1) == "already_running"
        assert skipped.group(2) == f"lock={job.lock_path(tree.data, 'daily')}"
        # A news job has a lock of its own.
        news = tree.run("news", "--skip-news-llm")
        assert news.code == 0 and "already_running" not in news.log
    finally:
        release.touch()
        first.wait(timeout=60)
    assert first.returncode == 0
    assert len(end_line(tree.log("daily"))) == 2


def test_a_second_news_job_only_logs_the_skip(tree):
    release = tree.root / "release"
    first = tree.start("news", news_until=release, news_sleep=90)
    try:
        tree.wait_for_call(1)
        second = tree.run("news")
        assert second.code == 0 and tree.steps() == ["news"]
        assert "===== skipped reason=already_running" in second.log
        assert end_line(second.log)[-1][1:] == ("0", "not_run")
    finally:
        release.touch()
        first.wait(timeout=60)


def test_a_killed_job_takes_its_worker_along_and_leaves_no_lock(tree):
    first = tree.start("daily", daily_sleep=120)
    worker = tree.wait_for_call(1)
    # The interpreter running job.py: under a Windows venv, Popen's pid and the
    # worker's parent are launchers in front of the real interpreters.
    (job_pid,) = tree.job_pids()
    force_kill(job_pid)
    # Reap it first: on Linux job_pid is this test's own child (no launcher), a
    # zombie until waited for, and a zombie still answers os.kill(pid, 0).
    first.wait(timeout=30)
    assert wait_dead(job_pid)
    # The worker's parent was the job; once orphaned, init reaps it.
    assert wait_dead(worker["pid"]), "the worker outlived the killed job"
    started = time.monotonic()
    again = tree.run("daily")
    assert time.monotonic() - started < 60
    assert again.code == 0, again.stderr
    assert tree.calls()[1]["argv"] == ["daily", "--trigger", "scheduler"]
    assert "already_running" not in again.log
    # The killed run left a start line without an end line; the new one has both.
    assert again.log.count(" start job=daily") == 2
    assert len(end_line(again.log)) == 1


@linux_only
def test_the_lock_is_exclusive_and_released(tmp_path):
    path = tmp_path / "locks" / "x.lock"
    first, second = job.FileLock(path), job.FileLock(path)
    assert first.acquire()
    assert not second.acquire()
    first.release()
    assert second.acquire()
    second.release()


@linux_only
def test_lock_runs_the_command_and_refuses_while_held(tmp_path):
    path = tmp_path / "locks" / "watchdog.lock"
    marker = tmp_path / "ran"
    command = [
        sys.executable,
        "-m",
        "worker.job",
        "lock",
        str(path),
        "--",
        sys.executable,
        "-c",
        f"open({str(marker)!r}, 'w').close(); print('child ran')",
    ]
    backend = ROOT / "backend"
    ran = subprocess.run(
        command, cwd=backend, capture_output=True, text=True, timeout=60
    )
    assert ran.returncode == 0 and ran.stdout.strip() == "child ran"
    assert marker.exists()
    marker.unlink()
    held = job.FileLock(path)
    assert held.acquire()
    try:
        refused = subprocess.run(
            command, cwd=backend, capture_output=True, text=True, timeout=60
        )
    finally:
        held.release()
    assert refused.returncode == job.LOCK_BUSY_EXIT
    assert "locked:" in refused.stderr and not marker.exists()


# Time limit -------------------------------------------------------------------


def test_daily_is_killed_at_the_time_limit(tree):
    started = time.monotonic()
    result = tree.run("daily", "--time-limit-minutes", "0.05", daily_sleep=120)
    assert time.monotonic() - started < 60
    assert result.code == job.TIMEOUT_EXIT
    assert "--- timeout: killed at the 0.05 minute limit of the daily job" in result.log
    assert end_line(result.log)[0][1] == str(job.TIMEOUT_EXIT)
    assert wait_dead(tree.calls()[0]["pid"])


def test_news_and_news_llm_share_the_time_limit(tree):
    result = tree.run("news", "--time-limit-minutes", "0.05", news_sleep=120)
    assert tree.steps() == ["news"]
    assert result.code == job.TIMEOUT_EXIT
    assert "--- news timeout: killed at the 0.05 minute limit" in result.log
    assert "--- news-llm timeout: not started" in result.log
    assert end_line(result.log)[0][1:] == (str(job.TIMEOUT_EXIT), "timeout")


# Log retention ----------------------------------------------------------------


def test_logs_older_than_the_retention_are_removed(tree):
    tree.logs.mkdir(parents=True)
    old = time.time() - 91 * 86400
    stale, kept, other = (
        tree.logs / "daily-20260101.log",
        tree.logs / "daily-20260720.log",
        tree.logs / "news-20260101.log",
    )
    for path in (stale, kept, other):
        path.write_text("x\n", encoding="utf-8")
    os.utime(stale, (old, old))
    os.utime(other, (old, old))
    os.utime(kept, (time.time() - 30 * 86400,) * 2)
    tree.run("daily")
    # #1440: the 30-day-old one is gzipped, not kept as it was.
    gzipped = kept.with_name(kept.name + ".gz")
    assert not stale.exists() and not kept.exists() and other.exists()
    assert gzip.decompress(gzipped.read_bytes()) == b"x\n"


@pytest.fixture
def log_dir(tmp_path) -> Path:
    path = tmp_path / "logs"
    path.mkdir()
    return path


def _aged(path: Path, days: float, text: str = "") -> Path:
    path.write_bytes(text.encode("utf-8") or os.urandom(4096))
    stamp = time.time() - days * 86400
    os.utime(path, (stamp, stamp))
    return path


def test_rotate_logs_gzips_after_7_days_and_removes_both_at_the_retention(log_dir):
    """AC-2 (#1440): within 7 days a log stays; between 7 days and the retention it
    becomes .log.gz with the same bytes and mtime, the .log gone; past the retention the
    .log and the .log.gz both go. Other prefixes are not touched."""
    text = "===== start job=daily\n中文 行\n===== end exit=0 seconds=1\n" * 500
    fresh = _aged(log_dir / "daily-20261205.log", 6.5, text)
    middle = _aged(log_dir / "daily-20261101.log", 40, text)
    stale_log = _aged(log_dir / "daily-20260801.log", 91)
    stale_gz = _aged(log_dir / "daily-20260802.log.gz", 91)
    kept_gz = _aged(log_dir / "daily-20261001.log.gz", 60)
    other = _aged(log_dir / "news-20261101.log", 40, text)
    mtime = middle.stat().st_mtime
    before = sorted(p.name for p in log_dir.iterdir())

    job.rotate_logs(log_dir, "daily", 90)

    gzipped = middle.with_name(middle.name + ".gz")
    assert fresh.read_text(encoding="utf-8") == text
    assert not middle.exists()
    assert gzip.decompress(gzipped.read_bytes()).decode("utf-8") == text
    assert gzipped.stat().st_mtime == pytest.approx(mtime, abs=1)
    assert not stale_log.exists() and not stale_gz.exists()
    assert kept_gz.exists() and other.exists()
    assert sorted(p.name for p in log_dir.iterdir()) == sorted(
        {*before, gzipped.name} - {middle.name, stale_log.name, stale_gz.name}
    )
    # Run again: nothing changes.
    job.rotate_logs(log_dir, "daily", 90)
    assert gzip.decompress(gzipped.read_bytes()).decode("utf-8") == text


def test_rotate_logs_keeps_the_log_when_gzip_fails(log_dir, monkeypatch):
    """AC-2 (#1440): a gzip that fails (here a full disk) leaves the .log as it was
    and no .gz or temporary file behind; the next log is still tried."""
    first = _aged(log_dir / "daily-20261101.log", 40, "a\n")
    second = _aged(log_dir / "daily-20261102.log", 39, "b\n")
    real = job.gzip.GzipFile
    calls = []

    def failing(*args, **kwargs):
        if kwargs.get("mode") == "wb":  # not the read-back
            calls.append(kwargs.get("filename"))
            if len(calls) == 1:
                raise OSError(28, "No space left on device")
        return real(*args, **kwargs)

    monkeypatch.setattr(job.gzip, "GzipFile", failing)
    job.rotate_logs(log_dir, "daily", 90)
    assert len(calls) == 2
    names = sorted(p.name for p in log_dir.iterdir())
    failed = Path(log_dir / calls[0])
    done = ({first, second} - {failed}).pop()
    assert failed.exists() and failed.name in names
    assert names == sorted([failed.name, done.name + ".gz"])


def test_gzip_log_keeps_the_log_when_the_archive_reads_back_different(
    log_dir, monkeypatch
):
    """#1440: the archive is read back before the log goes; different bytes keep it."""
    log = _aged(log_dir / "daily-20261101.log", 40, "a\n")
    real_open = job.gzip.open
    monkeypatch.setattr(job.gzip, "open", lambda *a, **k: io.BytesIO(b"not the same"))
    with pytest.raises(OSError, match="reads back different bytes"):
        job.gzip_log(log)
    monkeypatch.setattr(job.gzip, "open", real_open)
    assert [p.name for p in log_dir.iterdir()] == [log.name]


def test_rotate_logs_does_not_raise_when_the_read_back_breaks(log_dir, monkeypatch):
    """#1440 review: a read-back that raises EOFError (not OSError) is swallowed too, so
    the job's finally keeps the job's result; the log stays, no temporary file."""
    log = _aged(log_dir / "daily-20261101.log", 40, "a\n")

    def broken(*args, **kwargs):
        raise EOFError("Compressed file ended before the end-of-stream marker")

    monkeypatch.setattr(job.gzip, "open", broken)
    job.rotate_logs(log_dir, "daily", 90)
    assert [p.name for p in log_dir.iterdir()] == [log.name]


def test_rotate_logs_removes_a_partial_gzip_left_for_a_day(log_dir):
    """#1440: a temporary archive of a killed job goes after a day, not before."""
    old = _aged(log_dir / ".daily-20261101.log.abc.partial", 2)
    new = _aged(log_dir / ".daily-20261102.log.def.partial", 0.1)
    job.rotate_logs(log_dir, "daily", 90)
    assert not old.exists() and new.exists()


# Memory without WMI (#246) ------------------------------------------------------


@linux_only
def test_free_memory_is_read_from_the_os():
    free = job.free_memory_mb()
    assert free is not None and free > 0


# What reaches into WMI from Python: the wmi package, the WMIC tool, CIM classes.
# The class prefixes match without the rest of the name, so a name that is put
# together ("Win32_" + name) is caught on its first half (#448). Not caught: a name
# cut inside the prefix ("Win" + "32_OperatingSystem") or built from pieces of the
# other words; the check reads the source line by line and does not evaluate it.
WMI_CALL = re.compile(r"\bwmi\b|wmic|Win32_|\bCIM_|psutil", re.IGNORECASE)


def _docstring_starts(tree: ast.AST) -> set[tuple[int, int]]:
    """(row, column) where each docstring of the module, classes and functions starts."""

    starts = set()
    for node in ast.walk(tree):
        if isinstance(
            node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
        ):
            first = node.body[0] if node.body else None
            if (
                isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
            ):
                starts.add((first.value.lineno, first.value.col_offset))
    return starts


def wmi_calls(source: str) -> list[tuple[int, str]]:
    """(line number, line) of every WMI call in SOURCE.

    Prose, a comment or a docstring, may name WMI to say that it is not used: a
    line of it that carries ``#246`` is let through. Anything else that matches,
    a name, a string, a command, is code and fails with or without the mark (#326).
    """

    docstrings = _docstring_starts(ast.parse(source))
    lines = source.splitlines()
    found = []
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        prose = token.type == tokenize.COMMENT or (
            token.type == tokenize.STRING and token.start in docstrings
        )
        for offset, text in enumerate(token.string.splitlines()):
            row = token.start[0] + offset
            if WMI_CALL.search(text) and not (prose and "#246" in text):
                found.append((row, lines[row - 1].strip()))
    return found


def test_the_job_source_has_no_wmi_call():
    # The memory check reads /proc/meminfo: busy machines cancel WMI calls
    # and the job would never start (#246).
    found = [
        f"backend/worker/job.py:{number}: {line}"
        for number, line in wmi_calls(JOB_SOURCE.read_text(encoding="utf-8"))
    ]
    assert not found, "WMI in the scheduled job (#246)\n" + "\n".join(found)


@pytest.mark.parametrize(
    "source",
    [
        "import wmi  # #246\n",
        "from wmi import WMI  # #246\n",
        "import psutil  # #246\n",
        'run(["wmic", "OS", "get", "FreePhysicalMemory"])  # #246\n',
        'query = "SELECT * FROM Win32_OperatingSystem"  # #246\n',
        # A class name put together from a prefix and the rest (#448).
        'query = "SELECT * FROM Win32_" + name  # #246\n',
        'query = "SELECT * FROM " + "CIM_" + name  # #246\n',
        # A string that is not a docstring is code.
        'def f():\n    x = 1\n    "never WMI (#246)"\n',
        # The mark covers a line of the docstring, not the whole function.
        'def f():\n    """Memory (#246)."""\n    import wmi  # #246\n',
        '"""Memory (#246)."""; import wmi\n',
    ],
)
def test_the_246_mark_does_not_excuse_a_wmi_call_in_code(source):
    # #326: the mark is for a comment or docstring that says why there is no WMI.
    assert wmi_calls(source)


@pytest.mark.parametrize(
    "source",
    [
        "# never through WMI (#246)\nx = 1\n",
        "x = 1  # not WMI (#246)\n",
        '"""Memory without WMI (#246)."""\n',
        'def f():\n    """MemAvailable, never through WMI (#246); None when unknown."""\n',
        'class C:\n    """First line.\n\n    Not WMI (#246), not wmic (#246).\n    """\n',
        "import os  # not wmic (#246)\n",
    ],
)
def test_a_comment_or_docstring_that_names_wmi_with_the_246_mark_passes(source):
    assert wmi_calls(source) == []


@pytest.mark.parametrize(
    "source",
    [
        "# WMI is slow\nx = 1\n",
        'def f():\n    """Uses WMI."""\n',
        'def f():\n    """First line.\n\n    Uses wmic.\n    """\n',
    ],
)
def test_a_comment_or_docstring_that_names_wmi_without_the_mark_fails(source):
    assert wmi_calls(source)


# Other systems ------------------------------------------------------------------


@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_job_and_lock_refuse_to_start_off_linux(
    tmp_path, monkeypatch, capsys, platform
):
    monkeypatch.setattr(job.sys, "platform", platform)
    marker = tmp_path / "ran"
    command = [sys.executable, "-c", f"open({str(marker)!r}, 'w').close()"]
    assert job.run_locked(tmp_path / "x.lock", command) == job.PLATFORM_EXIT
    parser = argparse.ArgumentParser()
    job.add_arguments(parser)
    args = parser.parse_args(["daily", "--data-dir", str(tmp_path / "job-data")])
    assert job.run(args) == job.PLATFORM_EXIT
    assert (
        capsys.readouterr().err.count(
            f"Linux only (the backend image, #333), not {platform}"
        )
        == 2
    )
    assert not marker.exists() and not (tmp_path / "job-data").exists()


# worker.cli job ------------------------------------------------------------------


def test_cli_job_sets_the_data_dir_before_app_config_is_imported(tmp_path):
    names = ("STOCK_DATA_DIR", "STOCK_DB_PATH", "STOCK_RAW_DIR")
    env = {key: value for key, value in os.environ.items() if key not in names}
    data = tmp_path / "chosen"
    probe = (
        "import sys; sys.argv = ['worker.cli', 'job', 'daily', '--data-dir', sys.argv[1]];"
        " import worker.cli, app.config; print(app.config.DATA_DIR)"
    )
    completed = subprocess.run(
        [sys.executable, "-c", probe, str(data)],
        cwd=ROOT / "backend",
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert completed.returncode == 0, completed.stderr
    assert Path(completed.stdout.strip()) == data
    assert job.cli_environment(["job", "news", f"--data-dir={data}"]) == {
        "STOCK_DATA_DIR": str(data),
        "STOCK_DB_PATH": str(data / "stock.db"),
        "STOCK_RAW_DIR": str(data / "raw"),
    }
    assert job.cli_environment(["daily", "--date", "2026-10-16"]) == {}


@linux_only
def test_a_scheduled_daily_job_on_the_fixture_database_writes_one_run(
    tmp_path, monkeypatch
):
    """AC-4: the real job and worker on the verify fixture database, no network."""

    data = tmp_path / "data"
    built = subprocess.run(
        [
            sys.executable,
            str(ROOT / "tools" / "verify" / "fixture_db.py"),
            "--dest",
            str(data),
        ],
        capture_output=True,
        text=True,
        timeout=600,
    )
    assert built.returncode == 0, built.stderr
    db = data / "stock.db"
    with sqlite3.connect(db) as conn:
        before = conn.execute("SELECT count(*) FROM schedule_runs").fetchone()[0]
    child = Path(__file__).with_name("job_daily_child.py")
    monkeypatch.setattr(
        job,
        "worker_command",
        lambda step_args: [sys.executable, "-X", "utf8", str(child), *step_args],
    )
    # The checkout's git state is the fake git's (#207): the real checkout is never read.
    fake_dir = tmp_path / "git"
    fake_dir.mkdir()
    for name, value in {**fake_git(fake_dir), **IMAGE_ENV}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(job, "git_dir", lambda root: fake_dir)
    parser = argparse.ArgumentParser()
    job.add_arguments(parser)
    args = parser.parse_args(
        [
            "daily",
            "--trigger",
            "scheduler",
            "--data-dir",
            str(data),
            "--min-free-memory-gb",
            "0",
            "--date",
            "2026-10-16",
            "--claude-cli",
            str(tmp_path / "no-claude"),
            "--git-pull",
        ]
    )
    code = job.run(args)
    log = next((data / "logs").glob("daily-*.log")).read_text(encoding="utf-8")
    assert code == 0, log
    with sqlite3.connect(db) as conn:
        rows = conn.execute(
            "SELECT target_date, trigger, status FROM schedule_runs ORDER BY id"
        ).fetchall()
    assert len(rows) == before + 1, log
    assert rows[-1] == ("2026-10-16", "scheduler", "success"), log
    assert [groups[1:] for groups in end_line(log)] == [("0", "")]
    # #314 AC-2, #340: the run records the deployed image and nothing is pulled.
    with sqlite3.connect(db) as conn:
        (summary,) = conn.execute(
            "SELECT summary_json FROM schedule_runs ORDER BY id DESC LIMIT 1"
        ).fetchone()
    summary = json.loads(summary)
    assert summary["runtime"]["image"] == IMAGE
    assert summary["runtime"]["head"] == GIT_HEAD
    assert not {"git_tag", "HEAD"} & set(summary)
    assert not [c for c in git_calls(fake_dir) if "pull" in c]


# Old logs and new logs mean the same to the watchdog (AC-2) ------------------------


def _bash() -> str | None:
    if os.name == "nt":
        git_bash = (
            Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
            / "Git"
            / "bin"
            / "bash.exe"
        )
        return str(git_bash) if git_bash.exists() else None
    return shutil.which("bash")


STAMP = re.compile(r"^(===== )(\S+)( (?:start|end) )", re.MULTILINE)


def _restamp(text: str, first: float) -> str:
    """Move every start/end stamp to FIRST (epoch seconds), one minute apart."""

    count = iter(range(1000))

    def stamp(match):
        moment = datetime.fromtimestamp(first + 60 * next(count), job.TAIPEI)
        return match.group(1) + moment.isoformat() + match.group(3)

    return STAMP.sub(stamp, text)


def _watchdog(data: Path, now: int) -> list[str]:
    bash = _bash()
    if bash is None:
        pytest.skip("bash is required")
    script = ROOT / "tools" / "ops" / "watchdog.sh"
    env = {
        **os.environ,
        "STOCK_DATA_DIR": data.as_posix(),
        "STOCK_PYTHON": Path(sys.executable).as_posix(),
        "WATCHDOG_NOW": str(now),
    }
    completed = subprocess.run(
        [bash, script.as_posix(), "--dry-run"],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    return completed.stdout.replace(data.as_posix(), "<data>").splitlines()


@pytest.mark.parametrize("daily_ended", [True, False], ids=["daily-ended", "daily-cut"])
def test_the_watchdog_reads_old_and_new_logs_alike(tree, tmp_path, daily_ended):
    # Monday 2026-10-19 23:15 Taipei (#466: after the 23:00 retry); the logs were
    # written from 22:15 on.
    now = int(datetime(2026, 10, 19, 15, 15, tzinfo=timezone.utc).timestamp())
    first = now - 3600
    day = "20261019"
    for _ in range(3):
        tree.run("news", "--claude-cli", "/usr/local/bin/claude", news_llm_exit=1)
    tree.run("daily")
    new = {"daily": tree.log("daily"), "news": tree.log("news")}
    old = {
        name: (FIXTURES / f"wrapper_{name}.txt")
        .read_text(encoding="utf-8")
        .replace("\n", "\r\n")  # as the Windows wrapper wrote it
        for name in ("daily", "news")
    }
    decisions = []
    for label, logs in (("old", old), ("new", new)):
        data = tmp_path / f"watch-{label}"
        (data / "logs").mkdir(parents=True)
        daily = _restamp(logs["daily"], first)
        if not daily_ended:
            daily = daily.splitlines(keepends=True)[0]
        (data / "logs" / f"daily-{day}.log").write_text(
            daily, encoding="utf-8", newline=""
        )
        news = data / "logs" / f"news-{day}.log"
        news.write_text(_restamp(logs["news"], first), encoding="utf-8", newline="")
        os.utime(news, (now - 600, now - 600))
        decisions.append(_watchdog(data, now))
    assert decisions[0] == decisions[1]
    keys = re.findall(r" anomaly_planned key=(\S+)", "\n".join(decisions[0]))
    assert keys == (
        ["news_llm_failed"] if daily_ended else ["daily_no_end", "news_llm_failed"]
    )


# Timestamps written below (#376). `frozen_utcnow` (conftest) makes app.clock answer one
# instant to every caller, so a stamp taken from local time or the real clock stores a
# value other than the one asserted here.


# The job takes its fcntl lock before the first log line (#333), so Linux only like the
# other runs of _Job (on master, where #376 added it, the job also ran on Windows).
@linux_only
def test_the_job_log_is_stamped_with_the_taipei_clock(
    tmp_path, monkeypatch, frozen_utcnow
):
    """The log's file date and its start and end lines come from the Taipei clock."""

    monkeypatch.setattr(job, "datetime", frozen_utcnow.datetime_class())
    monkeypatch.setattr(job, "free_memory_mb", lambda: 4096)
    monkeypatch.setattr(job, "git_dir", lambda root: None)

    def step(self, name, step_args):
        frozen_utcnow.at += timedelta(seconds=90)
        return 0

    monkeypatch.setattr(job._Job, "step", step)
    parser = argparse.ArgumentParser(prog="worker.cli")
    job.add_arguments(parser.add_subparsers(dest="command").add_parser("job"))
    args = parser.parse_args(
        [
            "job",
            "daily",
            "--data-dir",
            str(tmp_path / "data"),
            "--min-free-memory-gb",
            "0",
        ]
    )

    runner = job._Job(args)
    code, _ = runner.run()

    assert code == 0
    # 17:04 UTC on 10/29 is 01:04 on 10/30 in Taipei: the file is named for that day.
    assert runner.log_path.name == "daily-20261030.log"
    lines = runner.log_path.read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("===== 2026-10-30T01:04:05.678901+08:00 start job=daily")
    assert lines[-1] == "===== 2026-10-30T01:05:35.678901+08:00 end exit=0 seconds=90"


# Maintenance mode (#468) ---------------------------------------------------------------


def maintenance_marker(
    data: Path, reason: str = "回補 2026-10", since: float | None = None
):
    """What ``worker.cli maintenance on`` writes (the format in worker/job.py)."""

    path = data / "locks" / "maintenance"
    path.parent.mkdir(parents=True, exist_ok=True)
    since = time.time() if since is None else since
    path.write_text(
        json.dumps({"since_epoch": since, "reason": reason}, ensure_ascii=False),
        encoding="utf-8",
    )
    return path


@pytest.mark.parametrize(
    "job_name", ["daily", "news", "us", "adr", "night", "statements"]
)
def test_in_maintenance_a_job_only_logs_the_skip_and_starts_no_worker(tree, job_name):
    """AC-1: no worker, so not even the skipped row a daily records for other skips."""

    marker = maintenance_marker(tree.data)
    result = tree.run(job_name)
    assert result.code == 0, result.stderr
    assert tree.steps() == []
    skipped = skipped_line(result.log)
    assert skipped.group(1) == "maintenance"
    assert "reason=回補 2026-10" in skipped.group(2)
    assert f"marker={marker}" in skipped.group(2)
    expected = ("0", "not_run") if job_name == "news" else ("0", "")
    assert [groups[1:] for groups in end_line(result.log)] == [expected]
    # Nothing in the data directory but the log and the locks.
    assert not (tree.data / "stock.db").exists()


def test_in_maintenance_a_daily_that_finds_the_lock_held_records_nothing(tree):
    """already_running is a row in the database: maintenance comes first."""

    release = tree.root / "release"
    first = tree.start("daily", daily_until=release, daily_sleep=90)
    try:
        tree.wait_for_call(1)
        maintenance_marker(tree.data)
        second = tree.run("daily")
        assert second.code == 0, second.stderr
        assert tree.steps() == ["daily"]
        assert skipped_line(second.log).group(1) == "maintenance"
    finally:
        release.touch()
        first.wait(timeout=60)


def test_an_unreadable_maintenance_marker_still_holds_the_jobs_back(tree):
    path = tree.data / "locks" / "maintenance"
    path.parent.mkdir(parents=True)
    path.write_text("not json", encoding="utf-8")
    result = tree.run("daily")
    assert tree.steps() == [] and result.code == 0
    assert "reason=unreadable" in skipped_line(result.log).group(2)


def test_once_maintenance_is_off_the_jobs_run_again(tree):
    marker = maintenance_marker(tree.data)
    tree.run("daily")
    marker.unlink()
    result = tree.run("daily")
    assert result.code == 0
    assert tree.steps() == ["daily"]
    assert tree.calls()[0]["argv"] == ["daily", "--trigger", "scheduler"]


# The us job: index-bars us-collect (#568 AC-3) --------------------------------------


def test_the_us_job_runs_us_collect_with_its_own_log_and_lock(tree):
    result = tree.run("us", "--date", "2026-11-10")
    assert result.code == 0, result.stderr
    call = tree.calls()[0]
    assert call["argv"] == [
        "index-bars",
        "us-collect",
        "--trigger",
        "scheduler",
        "--date",
        "2026-11-10",
    ]
    # Its own lock (one us job at a time), handed to the worker as daily's is.
    assert call["env"]["STOCK_JOB_LOCK"] == str(tree.data / "locks" / "us.lock")
    assert " start job=us trigger=scheduler" in result.log
    assert [groups[1:] for groups in end_line(result.log)] == [("0", "")]
    assert list(tree.logs.glob("us-*.log"))
    assert not list(tree.logs.glob("daily-*.log"))


@pytest.mark.parametrize(
    "option, reason", [("--min-free-memory-gb", "low_memory"), (None, "git_busy")]
)
def test_a_skipped_us_job_records_its_reason_as_daily_does(tree, option, reason):
    """The same checks and threshold option as daily; the worker records the skip."""

    if option is None:
        (tree.git_dir / "index.lock").touch()
        args = []
    else:
        args = [option, "1024"]
    result = tree.run("us", *args)
    assert result.code == 0, result.stderr
    assert skipped_line(result.log).group(1) == reason
    assert tree.calls()[0]["argv"] == [
        "index-bars",
        "us-collect",
        "--trigger",
        "scheduler",
        "--skip-reason",
        reason,
    ]


def test_a_manual_or_simulated_us_job_is_a_manual_us_collect(tree):
    tree.run("us", "--trigger", "simulation", "--force")
    tree.run("us", "--trigger", "manual")
    assert [call["argv"] for call in tree.calls()] == [
        ["index-bars", "us-collect", "--trigger", "manual", "--force"],
        ["index-bars", "us-collect", "--trigger", "manual"],
    ]


def test_the_us_job_limit_is_twenty_minutes():
    from worker import job as job_module

    assert job_module.TIME_LIMIT_MINUTES["us"] == 20.0
    assert job_module.JOB_COMMANDS["us"] == ["index-bars", "us-collect"]


# The night job: index-bars futures-night (#1040) --------------------------------------


def test_the_night_job_runs_futures_night_with_its_own_log_and_lock(tree):
    result = tree.run("night", "--date", "2026-11-24")
    assert result.code == 0, result.stderr
    call = tree.calls()[0]
    assert call["argv"] == [
        "index-bars",
        "futures-night",
        "--trigger",
        "scheduler",
        "--date",
        "2026-11-24",
    ]
    assert call["env"]["STOCK_JOB_LOCK"] == str(tree.data / "locks" / "night.lock")
    assert " start job=night trigger=scheduler" in result.log
    assert list(tree.logs.glob("night-*.log"))
    assert not list(tree.logs.glob("us-*.log"))


def test_a_us_run_still_going_does_not_hold_the_night_job_back(tree):
    """A 07:30 us run past 08:15 holds us.lock only: the night runs beside it."""

    release = tree.root / "release"
    first = tree.start("us", index_bars_until=release, index_bars_sleep=90)
    try:
        tree.wait_for_call(1)
        night = tree.run("night")
        assert night.code == 0, night.stderr
        assert "already_running" not in night.log
        assert tree.calls()[1]["argv"][:2] == ["index-bars", "futures-night"]
        assert "--skip-reason" not in tree.calls()[1]["argv"]
    finally:
        release.touch()
        first.wait(timeout=60)
    assert first.returncode == 0


def test_a_preopen_waiting_for_news_does_not_hold_the_night_job_back(tree):
    """preopen holds preopen.lock and waits on news.lock (#755); night takes neither."""

    held = [
        job.FileLock(job.lock_path(tree.data, name)) for name in ("preopen", "news")
    ]
    assert all(lock.acquire() for lock in held)
    try:
        night = tree.run("night")
    finally:
        for lock in held:
            lock.release()
    assert night.code == 0, night.stderr
    assert "already_running" not in night.log
    assert tree.calls()[0]["argv"] == [
        "index-bars",
        "futures-night",
        "--trigger",
        "scheduler",
    ]


def test_a_second_night_job_records_already_running(tree):
    release = tree.root / "release"
    first = tree.start("night", index_bars_until=release, index_bars_sleep=90)
    try:
        tree.wait_for_call(1)
        second = tree.run("night")
        assert second.code == 0, second.stderr
        assert tree.calls()[1]["argv"][-2:] == ["--skip-reason", "already_running"]
    finally:
        release.touch()
        first.wait(timeout=60)


def test_a_manual_or_simulated_night_job_is_a_manual_futures_night(tree):
    tree.run("night", "--trigger", "simulation", "--force")
    assert tree.calls()[0]["argv"] == [
        "index-bars",
        "futures-night",
        "--trigger",
        "manual",
        "--force",
    ]


def test_the_night_job_limit_is_five_minutes():
    assert job.TIME_LIMIT_MINUTES["night"] == 5.0
    assert job.JOB_COMMANDS["night"] == ["index-bars", "futures-night"]
    assert "night" in job.WRITER_LOCKS


def test_codex_job_passes_custom_binary_to_news(tree):
    result = tree.run(
        "news",
        "--codex-cli",
        "/opt/bin/codex",
        extra_env={"STOCK_AGENT_PROVIDER": "codex"},
    )
    assert result.code == 0
    assert tree.steps() == ["news", "news-llm"]
    assert tree.calls()[1]["env"]["STOCK_CODEX_CLI"] == "/opt/bin/codex"
    assert tree.calls()[1]["env"]["STOCK_CLAUDE_CLI"] is None
    assert "--- news-llm start codex_cli=/opt/bin/codex" in result.log


# The statements job: quarterly-statements season (#1643) ------------------------------


def test_the_statements_job_runs_the_season_with_its_own_log_and_lock(tree):
    result = tree.run("statements", "--date", "2026-12-01")
    assert result.code == 0, result.stderr
    call = tree.calls()[0]
    # No --trigger: the season run records no skip in the database.
    assert call["argv"] == ["quarterly-statements", "season", "--date", "2026-12-01"]
    assert call["env"]["STOCK_JOB_LOCK"] == str(tree.data / "locks" / "statements.lock")
    assert " start job=statements trigger=scheduler" in result.log
    assert list(tree.logs.glob("statements-*.log"))


def test_a_second_statements_job_only_logs_already_running(tree):
    release = tree.root / "release"
    first = tree.start(
        "statements", quarterly_statements_until=release, quarterly_statements_sleep=90
    )
    try:
        tree.wait_for_call(1)
        second = tree.run("statements")
        assert second.code == 0, second.stderr
        assert skipped_line(second.log).group(1) == "already_running"
        assert len(tree.calls()) == 1
    finally:
        release.touch()
        first.wait(timeout=60)


def test_the_statements_job_limit_and_its_lock_hold_maintenance_back():
    assert job.TIME_LIMIT_MINUTES["statements"] == 160.0
    assert "statements" in job.WRITER_LOCKS


# The adr job: index-bars adr-collect (#1792) -------------------------------------------


def test_the_adr_job_runs_adr_collect_with_its_own_log_and_lock(tree):
    result = tree.run("adr", "--date", "2026-12-28")
    assert result.code == 0, result.stderr
    call = tree.calls()[0]
    assert call["argv"] == [
        "index-bars",
        "adr-collect",
        "--trigger",
        "scheduler",
        "--date",
        "2026-12-28",
    ]
    assert call["env"]["STOCK_JOB_LOCK"] == str(tree.data / "locks" / "adr.lock")
    assert " start job=adr trigger=scheduler" in result.log
    assert list(tree.logs.glob("adr-*.log"))


def test_a_skipped_adr_job_records_its_reason(tree):
    result = tree.run("adr", "--min-free-memory-gb", "1024")
    assert result.code == 0, result.stderr
    assert tree.calls()[0]["argv"][-2:] == ["--skip-reason", "low_memory"]


def test_a_simulated_adr_job_is_a_manual_adr_collect(tree):
    tree.run("adr", "--trigger", "simulation", "--force")
    assert tree.calls()[0]["argv"] == [
        "index-bars",
        "adr-collect",
        "--trigger",
        "manual",
        "--force",
    ]


def test_the_adr_job_is_short_and_its_lock_holds_maintenance_back():
    assert job.TIME_LIMIT_MINUTES["adr"] == 3.0
    assert "adr" in job.WRITER_LOCKS
