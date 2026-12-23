"""tools/ops/daily_gate.py (#1838): when the evening's daily leaves room for other work.

Every time is passed in; no test reads the real clock, docker or the real logs.
"""

from __future__ import annotations

import gzip
import importlib.util
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
OPS = ROOT / "tools" / "ops"
for _path in (OPS, ROOT / "tools" / "research", ROOT / "tools" / "audit"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import daily_gate as gate  # noqa: E402

TAIPEI = timezone(timedelta(hours=8))
DAY = "2026-12-23"


def at(clock: str, day: str = DAY) -> datetime:
    return datetime.fromisoformat(f"{day}T{clock}:00+08:00").astimezone(timezone.utc)


def a_round(
    start: str,
    end: str | None,
    code: int = 0,
    status: str | None = "success",
    trigger: str = "scheduler",
    day: str = DAY,
    date: str = "default",
) -> str:
    text = (
        f"===== {day}T{start}:03.919915+08:00 start job=daily trigger={trigger} "
        f"date={date} force=False db=/data/stock.db free_mb=5010\n"
        "--- version image=x head=y\n--- stdout\n{\n"
        '  "collect": {\n    "status": "failed"\n  },\n'
    )
    if status:
        text += f'  "status": "{status}"\n}}\n\n'
    if end:
        text += f"===== {day}T{end}:40.577214+08:00 end exit={code} seconds=1657\n"
    return text


GOOD = a_round("21:30", "21:57")
RETRY = a_round("23:00", "23:00", status="skipped")


@pytest.fixture(autouse=True)
def no_real_log(monkeypatch, tmp_path):
    """Nothing here reaches the machine's docker, logs or an estimate of its shell."""
    gate._last.clear()
    monkeypatch.setattr(gate, "MOUNTED_LOGS", tmp_path / "not-mounted")
    monkeypatch.setenv("STOCK_EVENTS_DOCKER", str(tmp_path / "no-docker"))
    monkeypatch.delenv("STOCK_DATA_DIR", raising=False)
    monkeypatch.delenv(gate.MINUTES_ENV, raising=False)
    yield
    gate._last.clear()


@pytest.fixture
def mounted(monkeypatch, tmp_path):
    logs = tmp_path / "daily-logs"
    logs.mkdir()
    monkeypatch.setattr(gate, "MOUNTED_LOGS", logs)

    def write(text: str, day: str = DAY) -> Path:
        path = logs / f"daily-{day.replace('-', '')}.log"
        path.write_text(text, encoding="utf-8")
        return path

    return write


# --- AC-1: the condition ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "clock", "is_open"),
    [
        pytest.param(GOOD, "21:57", False, id="before-its-end-line"),
        pytest.param(GOOD, "21:58", True, id="success"),
        pytest.param(GOOD, "22:49", True, id="before-22:50"),
        pytest.param(GOOD, "22:50", False, id="from-22:50"),
        pytest.param(GOOD, "23:10", False, id="no-23:00-round"),
        pytest.param(GOOD + RETRY, "23:00", False, id="23:00-round-not-ended"),
        pytest.param(GOOD + RETRY, "23:01", True, id="23:00-round-ended"),
        pytest.param(
            GOOD + a_round("23:00", None, status=None), "23:29", False, id="23-running"
        ),
        pytest.param(
            GOOD + a_round("23:00", "23:05", 1, None), "23:29", False, id="23-failed"
        ),
        pytest.param(a_round("21:30", "21:40", 1), "22:30", False, id="failed"),
        pytest.param(
            a_round("21:30", "21:40", 2, "partial"), "22:30", False, id="partial"
        ),
        pytest.param(
            a_round("21:30", "21:40", 2, "partial") + a_round("23:00", "23:20"),
            "23:25",
            False,
            id="only-the-23:00-collect-succeeded",
        ),
        pytest.param(
            a_round("21:30", "21:31", 0, "skipped"), "22:30", False, id="low-memory"
        ),
        pytest.param(
            a_round("21:30", "21:31", 0, None), "22:30", False, id="maintenance"
        ),
        pytest.param(
            a_round("21:30", "21:31", 0, "non_trading_day"), "22:30", False, id="closed"
        ),
        pytest.param(a_round("21:30", None), "22:30", False, id="still-running"),
        pytest.param(
            a_round("21:30", "21:57", trigger="manual"), "22:30", False, id="manual"
        ),
        pytest.param(a_round("18:30", "18:50"), "22:30", False, id="earlier-round"),
        pytest.param(
            a_round("21:30", "21:57", date="2026-12-22"), "22:30", False, id="for-T-1"
        ),
        pytest.param(
            GOOD + a_round("22:10", None, trigger="manual"),
            "22:30",
            False,
            id="another-one-running",
        ),
        pytest.param(
            a_round("21:30", "21:57", day="2026-12-22"), "22:30", False, id="yesterday"
        ),
        pytest.param("", "22:30", False, id="empty"),
        pytest.param("===== x end exit=0 \n", "22:30", False, id="end-only"),
        pytest.param(
            "===== noon start job=daily trigger=scheduler date=default \n",
            "22:30",
            False,
            id="bad-time",
        ),
        pytest.param(
            GOOD.replace(" end exit=0 seconds", " end code=0 seconds"),
            "22:30",
            False,
            id="another-shape",
        ),
    ],
)
def test_the_evening_opens_only_after_a_success(text, clock, is_open):
    problem = gate.stop_problem(at(clock), read=lambda now: text)
    assert (problem is None) is is_open, problem
    if problem:
        assert "21:30-23:30 (daily job)" in problem


@pytest.mark.parametrize("text", [GOOD, a_round("21:30", None), "", "garbage"])
def test_everything_is_open_outside_the_window_and_nothing_is_read(text):
    def read(now):
        raise AssertionError("read outside the window")

    for clock in ("21:14", "23:30", "04:00"):
        assert gate.start_problem(at(clock), read=read) is None
        assert gate.stop_problem(at(clock), read=read) is None
        assert gate.hold(at(clock), read=read) == (False, None)


def test_a_start_is_refused_from_21_15_and_a_run_stops_from_21_30():
    closed = lambda now: ""  # noqa: E731
    assert "21:15-23:30" in gate.start_problem(at("21:15"), stops=True, read=closed)
    assert gate.stop_problem(at("21:29"), read=closed) is None
    assert gate.stop_problem(at("21:30"), read=closed) is not None
    assert gate.hold(at("21:29"), read=closed) == (False, None)
    assert gate.hold(at("21:30"), read=closed) == (True, None)


def _overlapped(ended: bool) -> str:
    """The 21:30 round succeeded; one started by hand at 22:45 runs past 23:00, whose round
    finds the lock held. Both write the one log, so the first one's end line comes last."""
    text = GOOD + (
        f"===== {DAY}T22:45:00+08:00 start job=daily trigger=manual date=default "
        "force=True db=/data/stock.db free_mb=5010\n--- version image=x head=y\n"
        f"===== {DAY}T23:00:03+08:00 start job=daily trigger=scheduler date=default "
        "force=False db=/data/stock.db free_mb=5010\n--- version image=x head=y\n"
        "===== skipped reason=already_running (lock=/data/locks/daily.lock)\n"
        '--- stdout\n{\n  "status": "skipped",\n}\n'
        f"===== {DAY}T23:00:13+08:00 end exit=0 seconds=10\n"
    )
    if ended:
        text += '--- stdout\n{\n  "status": "success"\n}\n'
        text += f"===== {DAY}T23:12:00+08:00 end exit=0 seconds=1620\n"
    return text


@pytest.mark.parametrize(
    ("clock", "ended"), [("22:46", False), ("23:01", False), ("23:15", True)]
)
def test_a_daily_still_running_behind_a_skipped_round_is_closed(clock, ended):
    """PR #1843 review: at 23:01 the last round had its end line, the running one not."""
    text = _overlapped(ended)
    assert gate.stop_problem(at(clock), read=lambda now: text) is not None


def test_a_killed_round_and_a_later_success_still_open():
    text = a_round("21:30", None, status=None) + a_round("21:50", "22:10")
    assert gate.stop_problem(at("22:15"), read=lambda now: text) is None


# --- the estimate ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("clock", "minutes", "ok"),
    [
        ("22:00", "50", True),
        ("22:00", "51", False),
        ("22:00", None, False),
        ("22:00", "", False),
        ("22:00", "0", False),
        ("22:00", "-5", False),
        ("22:00", "nan", False),
        ("22:00", "inf", False),
        ("22:00", "soon", False),
        # After the 23:00 round there is nothing left to cross.
        ("23:05", None, True),
    ],
)
def test_a_run_that_cannot_stop_must_end_by_22_50(monkeypatch, clock, minutes, ok):
    if minutes is not None:
        monkeypatch.setenv(gate.MINUTES_ENV, minutes)
    text = GOOD + RETRY
    problem = gate.start_problem(at(clock), read=lambda now: text)
    assert (problem is None) is ok, problem
    assert gate.start_problem(at(clock), stops=True, read=lambda now: text) is None


def test_the_estimate_is_not_needed_outside_the_opening_and_opens_nothing(monkeypatch):
    # 決定 8001211079 point 3: by day a run without it starts as before.
    assert gate.start_problem(at("15:00")) is None
    assert gate.start_problem(at("23:30")) is None
    monkeypatch.setenv(gate.MINUTES_ENV, "1")
    assert gate.start_problem(at("22:00")) is not None  # nothing mounted, no docker
    assert gate.start_problem(at("21:20"), read=lambda now: GOOD) is not None


# --- where the log is read, and every error is closed ----------------------------------


def test_the_mounted_log_opens_and_a_container_without_it_stays_closed(mounted):
    assert gate.stop_problem(at("22:00")) is not None
    mounted(GOOD)
    gate._last.clear()
    assert gate.stop_problem(at("22:00")) is None


def test_yesterdays_file_is_not_read_for_today(mounted):
    mounted(a_round("21:30", "21:57", day="2026-12-22"), day="2026-12-22")
    assert "FileNotFoundError" in gate.stop_problem(at("22:00"))


def test_the_schedulers_own_logs_are_read(monkeypatch, tmp_path):
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "daily-20261223.log").write_text(GOOD, encoding="utf-8")
    monkeypatch.setenv("STOCK_DATA_DIR", str(tmp_path))
    assert gate.stop_problem(at("22:00")) is None


def test_a_log_that_cannot_be_read_is_closed(mounted):
    path = mounted(GOOD)
    path.unlink()
    path.mkdir()
    assert "daily log not read" in gate.stop_problem(at("22:00"))


def test_a_broken_workflow_json_is_closed_and_does_not_exit(monkeypatch):
    class Broken:
        @staticmethod
        def get(key):
            raise SystemExit(2)  # workflow_config.require

    monkeypatch.setitem(sys.modules, "workflow_config", Broken)
    assert gate.window() == (21 * 60 + 30, 23 * 60 + 30)
    assert "SystemExit" in gate.stop_problem(at("22:00"))


def _docker(monkeypatch, tmp_path, body: str) -> None:
    script = tmp_path / "docker"
    script.write_text("#!/bin/sh\n" + body, encoding="utf-8", newline="\n")
    script.chmod(0o755)
    monkeypatch.setenv("STOCK_EVENTS_DOCKER", str(script))


@pytest.mark.skipif(sys.platform == "win32", reason="a sh script stands in for docker")
def test_the_host_reads_through_docker_exec(monkeypatch, tmp_path):
    assert gate.DOCKER_TIMEOUT == 5.0
    monkeypatch.setattr(gate, "DOCKER_TIMEOUT", 60.0)  # a loaded CI machine
    (tmp_path / "log.txt").write_text(GOOD, encoding="utf-8")
    _docker(
        monkeypatch,
        tmp_path,
        f'echo "$*" >>"{tmp_path}/calls"\n'
        'if [ "$1" = ps ]; then echo abc123; exit 0; fi\n'
        f'shift 2; [ "$1" = grep ] || exit 9; grep "$2" "$3" "{tmp_path}/log.txt"\n',
    )
    assert gate.stop_problem(at("22:00")) is None
    ps, run = (tmp_path / "calls").read_text().splitlines()
    assert "service=scheduler" in ps and "oneoff=False" in ps
    assert run.startswith("exec abc123 grep") and run.endswith(
        "/data/logs/daily-20261223.log"
    )
    # Asked again within a minute (raw_compress asks per file): not read again.
    assert gate.stop_problem(at("22:00") + timedelta(seconds=59)) is None
    assert len((tmp_path / "calls").read_text().splitlines()) == 2


@pytest.mark.skipif(sys.platform == "win32", reason="a sh script stands in for docker")
@pytest.mark.parametrize("body", ["exit 1\n", "exit 0\n", "exec sleep 30\n"])
def test_a_docker_that_fails_or_hangs_is_closed(monkeypatch, tmp_path, body):
    monkeypatch.setattr(gate, "DOCKER_TIMEOUT", 0.3)
    _docker(monkeypatch, tmp_path, body)
    assert "daily log not read" in gate.stop_problem(at("22:00"))


# --- the callers use it, and survive without it -------------------------------------------


def test_the_research_tools_and_the_audit_ask_the_gate(mounted, monkeypatch):
    import audit
    import backtest_research as research
    import raw_files

    mounted(GOOD)
    assert research.daily_window_problem(at("22:00")) is not None  # no estimate
    assert research.daily_window_problem(at("22:00"), stops=True) is None
    assert raw_files.daily_window_problem(at("22:00")) is not None
    assert audit.refusals(Path(__file__), {}, at("22:00"), 20.0, 5.0) == []
    assert research.window_check(lambda: at("22:00"))() is None
    assert "22:50" in research.window_check(lambda: at("22:50"))()
    monkeypatch.setenv(gate.MINUTES_ENV, "40")
    assert research.daily_window_problem(at("22:00")) is None
    assert raw_files.daily_window_problem(at("22:00")) is None


def test_the_worker_cli_asks_the_gate(mounted, monkeypatch):
    from worker import cli

    mounted(GOOD)
    held = "strategy-lists backfill"
    assert "STOCK_RUN_MINUTES" in cli.daily_window_problem(held, at("22:00"))
    monkeypatch.setenv(gate.MINUTES_ENV, "40")
    assert cli.daily_window_problem(held, at("22:00")) is None
    # chip_revisions stops it from 21:25 to 23:30 anyway.
    fixed = "chips short-balance --apply"
    assert cli.daily_window_problem(fixed, at("22:00")) is not None


def test_the_conversion_and_the_slots_ask_the_gate(mounted):
    import raw_compress
    import slots

    mounted(GOOD)
    assert raw_compress.window_problem(at("22:20")) is None
    assert raw_compress.window_problem(at("22:50")) is not None
    assert slots.in_daily(at("22:20").timestamp()) is False
    assert slots.in_daily(at("22:50").timestamp()) is True


def test_a_gate_that_cannot_be_loaded_keeps_the_fixed_window(monkeypatch):
    import backtest_research as research
    import commitments
    import event_queue
    import raw_compress
    from worker import cli

    def broken(*args, **kwargs):
        raise ImportError("daily_gate.py")

    monkeypatch.setattr(research, "_gate", broken)
    monkeypatch.setattr(cli, "_daily_gate", broken)
    monkeypatch.setattr(event_queue, "daily_gate", None)
    monkeypatch.setattr(raw_compress, "daily_gate", None)
    for clock, closed in (("21:14", False), ("22:00", True), ("23:30", False)):
        now = at(clock)
        assert (research.daily_window_problem(now) is not None) is closed
        assert (research.window_check(lambda: now)() is not None) is closed
        assert (cli.daily_window_problem("research-slim", now) is not None) is closed
        assert event_queue.in_daily(now.timestamp()) is closed
    assert "daily job" in raw_compress.window_problem(at("22:20"))
    assert raw_compress.window_problem(at("21:14")) is None
    # The fallbacks are the gate's own hours.
    assert research.DAILY_WINDOW == cli.DAILY_WINDOW == (21 * 60 + 15, 23 * 60 + 30)
    assert gate.start_window() == research.DAILY_WINDOW
    assert commitments.AVOID[1] == ("21:15", "23:30")


# --- command line ---------------------------------------------------------------------------


def test_check_before_a_docker_run(mounted, capsys):
    mounted(GOOD)
    assert gate.main(["check", "--minutes", "50"], now=at("22:00")) == 0
    assert gate.main(["check", "--minutes", "51"], now=at("22:00")) == 1
    assert "22:50" in capsys.readouterr().out
    assert gate.main(["check"], now=at("22:00")) == 1
    assert gate.main(["check"], now=at("12:00")) == 0
    assert gate.main(["check", "--force"], now=at("12:00")) == 64


def test_replay_lists_an_evening(tmp_path, capsys):
    plain = tmp_path / "daily-20261223.log"
    plain.write_text(GOOD + RETRY, encoding="utf-8")
    packed = tmp_path / "daily-20261222.log.gz"
    packed.write_bytes(
        gzip.compress(a_round("21:30", "21:40", 1, day="2026-12-22").encode())
    )
    assert gate.main(["replay", str(plain), str(packed)]) == 0
    good, bad = capsys.readouterr().out.splitlines()
    # 21:58 up to 22:50, and 23:01 up to 23:30.
    assert "opens=21:58 closes=22:50 again=23:01 gained=81min" in good
    assert "opens=- closes=- again=23:30 gained=0min" in bad


def test_the_module_loads_alone():
    """Loaded by path from tools/research and the worker: only the standard library."""
    code = (
        "import importlib.util as u,sys;"
        f"s=u.spec_from_file_location('g',{str(OPS / 'daily_gate.py')!r});"
        "m=u.module_from_spec(s);sys.modules['g']=m;s.loader.exec_module(m);"
        "print(m.start_window())"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-B", "-c", code], capture_output=True, text=True
    )
    assert done.stdout.strip() == "(1275, 1410)", done.stderr
    assert importlib.util.find_spec("daily_gate") is not None
