"""The event monitor's project event sources (Issue #1460, parent #1432).

event_queue.py loads the modules tools/ops/workflow.json ``event_sources`` names
(stock-lab's is tools/ops/stock_lab_events.py). AC-3: with none set, or with one that
cannot be imported or raises, the poll goes on: the GitHub, worktree and engineer
session events and the heartbeat as always, one monitor.log line per reason, and
patrol.sh says why there are no source lines. The harness is test_coordinator_scripts.py's
(the scripts run from a copy in tmp_path, gh and orca faked on PATH).
"""

from __future__ import annotations

import gzip
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from test_coordinator_scripts import NOW, OPS, Harness
from test_event_monitor import _comment, _coordinator, _pr, _records, _worktrees

NODE = shutil.which("node")
ENG = "cccccccc-3333-4333-8333-333333333333"


@pytest.fixture
def mon(tmp_path) -> Harness:
    h = Harness(tmp_path)
    h.answer("gh_pr_list", [_pr()])
    h.answer("gh_comments", [_comment(9, "2026-10-25T11:50:00Z")])
    h.answer("orca_worktree_list", _worktrees("task/316-a"))
    h.answer("orca_terminal_wait", _ok_wait())
    h.answer("orca_terminal_send", {"ok": True, "result": {"send": {}}})
    _coordinator(h, "2026-10-25T11:55:00Z")
    logs = h.data / "logs"
    (logs / "daily-20261025.log").write_text(
        "===== 2026-10-25T11:30:00Z end exit=1 seconds=60\n", encoding="utf-8"
    )
    (logs / "watchdog.log").write_text(
        "2026-10-25T11:45:00Z schedules_ok | 排程正常\n", encoding="utf-8"
    )
    # An engineer session stopped without a comment 40 minutes ago: engineer_waiting.
    sessions = logs / "sessions"
    sessions.mkdir(parents=True, exist_ok=True)
    (sessions / f"{ENG}.json").write_text(
        json.dumps(
            {
                "session_id": ENG,
                "state": "stopped",
                "cwd": "C:/wt/task/316-a",
                "branch": "task/316-a",
                "commented": False,
                "ended_at": "2026-10-25T11:20:00Z",
                "last_message": "等統籌",
            }
        ),
        encoding="utf-8",
    )
    return h


def _ok_wait() -> dict:
    return {"ok": True, "result": {"wait": {"satisfied": True}}}


def _sources(h: Harness, names: list[str] | None) -> None:
    """Set the copy's workflow.json event_sources; None leaves the key out."""
    path = h.ops / "workflow.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data.pop("event_sources", None)
    if names is not None:
        data["event_sources"] = names
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _module(h: Harness, name: str, text: str) -> None:
    (h.ops / f"{name}.py").write_text(text, encoding="utf-8")


def _poll(h: Harness, at: int = NOW) -> subprocess.CompletedProcess:
    result = h.run("monitor.sh", "--once", MONITOR_NOW=str(at))
    assert result.returncode == 0, result.stdout + result.stderr
    return result


def _patrol(h: Harness, at: int = NOW + 60) -> str:
    result = h.run(
        "patrol.sh",
        "--session-id",
        "coord",
        "--terminal",
        "term_coord",
        PATROL_NOW=str(at),
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def _kinds(h: Harness) -> set[str]:
    return {e["kind"] for e in _records(h, "event")}


def _log(h: Harness, word: str) -> list[str]:
    text = (h.data / "logs" / "monitor.log").read_text(encoding="utf-8")
    return [line for line in text.splitlines() if line.split()[1] == word]


def _beat(h: Harness) -> dict:
    return json.loads(
        (h.data / "logs" / "monitor-heartbeat.json").read_text(encoding="utf-8")
    )


GENERIC = {"pr_opened", "ci", "comment", "slots", "engineer_waiting"}


def test_stock_lab_source_as_configured(mon: Harness) -> None:
    """The repository's workflow.json: the daily end line is a job_end event and patrol
    prints the three lines it printed before #1460."""
    _poll(mon)
    assert _kinds(mon) == GENERIC | {"job_end"}
    out = _patrol(mon)
    assert (
        "排程 daily（monitor 2026-10-25T12:00:00Z）：daily-20261025.log"
        " ===== 2026-10-25T11:30:00Z end exit=1 seconds=60" in out
    )
    assert "排程 news（monitor 2026-10-25T12:00:00Z）：沒有日誌" in out
    assert "看門狗（monitor 2026-10-25T12:00:00Z）：2026-10-25T11:45:00Z" in out
    assert "事件來源" not in out
    assert _log(mon, "source_failed") == []


@pytest.mark.parametrize("names", [None, []], ids=["no-key", "empty"])
def test_no_event_source_set(mon: Harness, names) -> None:
    """AC-3: no source, no job_end; everything else as always, and one line in place of
    the three."""
    _sources(mon, names)
    _poll(mon)
    assert _kinds(mon) == GENERIC
    assert _beat(mon)["written_at"] == "2026-10-25T12:00:00Z"
    out = _patrol(mon)
    assert "沒有設定事件來源（tools/ops/workflow.json event_sources）" in out
    assert "排程 daily" not in out and "看門狗（" not in out
    assert _log(mon, "source_failed") == []


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("raise RuntimeError('boom at import')\n", "RuntimeError: boom at import"),
        ("def events(:\n", "SyntaxError"),
        ("STATUS = ()\n", "缺少 events、status"),
    ],
    ids=["raises", "syntax", "incomplete"],
)
def test_a_source_that_cannot_be_imported(mon: Harness, text: str, reason: str) -> None:
    """AC-3: a module that fails at import costs its own lines alone: stock-lab's source
    beside it, the GitHub, worktree and session events and the heartbeat go on;
    monitor.log has the reason once, patrol prints it."""
    _module(mon, "broken_source", text)
    _sources(mon, ["broken_source", "stock_lab_events"])
    _poll(mon)
    assert _kinds(mon) == GENERIC | {"job_end"}
    assert _beat(mon)["written_at"] == "2026-10-25T12:00:00Z"
    _poll(mon, NOW + 60)
    assert _beat(mon)["written_at"] == "2026-10-25T12:01:00Z"
    (line,) = _log(mon, "source_failed")  # once, not every poll
    assert " broken_source " in line and reason in line
    out = _patrol(mon, NOW + 120)
    found = [x for x in out.splitlines() if "事件來源 broken_source 讀不到：" in x]
    assert len(found) == 1 and reason in found[0], out
    assert "排程 daily（monitor 2026-10-25T12:01:00Z）" in out


def test_a_missing_module(mon: Harness) -> None:
    _sources(mon, ["no_such_source"])
    _poll(mon)
    assert _kinds(mon) == GENERIC
    (line,) = _log(mon, "source_failed")
    assert "ModuleNotFoundError" in line
    assert "事件來源 no_such_source 讀不到：ModuleNotFoundError" in _patrol(mon)


RAISES = """
STATUS = (("x", "某來源"),)
calls = 0


def events(logs, origin, now):
    raise OSError("disk gone")


def status(logs):
    return {"x": "fine"}
"""


def test_a_source_that_raises_while_polling(mon: Harness) -> None:
    """AC-3: events() raising is caught: the poll records the rest and wakes as always,
    monitor.log has the reason once, patrol prints it; when the source works again its
    lines come back and the reason goes."""
    _module(mon, "flaky_source", RAISES)
    _sources(mon, ["stock_lab_events", "flaky_source"])
    _poll(mon)
    assert _kinds(mon) == GENERIC | {"job_end"}
    # The wake went out for this poll's events.
    assert [r for r in _records(mon, "wake") if r["ok"]]
    _poll(mon, NOW + 60)
    (line,) = _log(mon, "source_failed")
    assert "flaky_source OSError: disk gone" in line
    out = _patrol(mon, NOW + 120)
    assert (
        "事件來源 flaky_source 讀不到：OSError: disk gone（monitor 2026-10-25T12:01:00Z）"
        in out
    )
    assert "某來源" not in out
    assert "排程 daily（monitor 2026-10-25T12:01:00Z）" in out
    _module(
        mon, "flaky_source", RAISES.replace('raise OSError("disk gone")', "return []")
    )
    _poll(mon, NOW + 180)
    out = _patrol(mon, NOW + 240)
    assert "某來源（monitor 2026-10-25T12:03:00Z）：fine" in out
    # But for the CLI versions (#1740): this harness has no scheduler container or CLIs.
    rest = [x for x in out.splitlines() if not x.startswith("CLI 版本：")]
    assert "讀不到" not in "\n".join(rest)
    assert len(_log(mon, "source_failed")) == 1


TIMED = """
STATUS = (("x", "某來源"),)


def events(logs, origin, now):
    return []


def status(logs):
    return {"x": "fine"}


def calls():
    return [
        ("fetch_a", 1.5, "ok"),
        ("fetch b", 1, "ok"),
        ("fetch_c", "1", "ok"),
        ("fetch_d", 2, "slow"),
        ("fetch_e", 0.25, "timeout"),
        "fetch_f",
    ]
"""


def test_a_source_reports_its_calls_and_bad_ones_are_dropped(mon: Harness) -> None:
    """#1613: a source's calls() go on monitor.sh's calls line with its own time; an
    entry of another shape is left out, the source's events and status as always. A
    calls() that raises costs only its entries."""
    _module(mon, "timed_source", TIMED)
    _sources(mon, ["timed_source"])
    _poll(mon)
    calls = _log(mon, "calls")[0]
    assert " fetch_a=1.50:ok " in calls and " fetch_e=0.25:timeout " in calls, calls
    assert re.search(r" source_timed_source=\d+\.\d\d:ok\b", calls), calls
    assert not re.search(r"fetch_[bcdf]|fetch b", calls), calls
    assert _log(mon, "source_failed") == []
    _module(
        mon,
        "timed_source",
        TIMED.replace(
            "    return [\n        (", "    raise OSError\n    return [\n        (", 1
        ),
    )
    _poll(mon, NOW + 60)
    calls = _log(mon, "calls")[-1]
    assert "fetch_" not in calls and " source_timed_source=" in calls, calls
    assert _log(mon, "source_failed") == []


def test_a_source_with_a_bad_event_is_dropped_alone(mon: Harness) -> None:
    _module(
        mon,
        "odd_source",
        "STATUS = ()\n"
        "def events(logs, origin, now):\n"
        "    return [{'id': 'odd:1', 'kind': 'odd'}]\n"
        "def status(logs):\n"
        "    return {}\n",
    )
    _sources(mon, ["odd_source", "stock_lab_events"])
    _poll(mon)
    assert not [e for e in _records(mon, "event") if e["kind"] == "odd"]
    assert _kinds(mon) == GENERIC | {"job_end"}
    assert "回傳的事件格式不對" in _log(mon, "source_failed")[0]


SOURCE = """
import datetime
import sys

STATUS = (("x", "某來源"),)


def events(logs, origin, now):
    return [{EVENT}]


def status(logs):
    return {STATUS_VALUE}
"""
GOOD_EVENT = (
    '{"id": "x:1", "kind": "x", "ref": "x", "summary": "s", "url": "", '
    '"at": None, "tier": "batch"}'
)


@pytest.mark.parametrize(
    ("event", "status", "reason"),
    [
        (
            GOOD_EVENT.replace('"at": None', '"at": datetime.datetime(2026, 10, 25)'),
            '{"x": "fine"}',
            "事件的 at 要是字串或 null",
        ),
        (GOOD_EVENT.replace('"url": ""', '"url": 3'), '{"x": "fine"}', "url"),
        (
            GOOD_EVENT.replace('"tier": "batch"', '"tier": "batch", "seq": 0'),
            '{"x": "fine"}',
            "不認得的鍵 seq",
        ),
        (
            GOOD_EVENT.replace('"summary": "s"', '"summary": "s", "detected_at": "x"'),
            '{"x": "fine"}',
            "不認得的鍵 detected_at",
        ),
        (GOOD_EVENT, '{("x", 1): "fine"}', "status() 要回傳鍵與值都是字串的物件"),
        (GOOD_EVENT, '{"x": 1}', "status() 要回傳鍵與值都是字串的物件"),
        (GOOD_EVENT, "sys.exit(3)", "SystemExit: 3"),
        ("sys.exit(4)", '{"x": "fine"}', "SystemExit: 4"),
    ],
    ids=[
        "at-datetime",
        "url-number",
        "own-seq",
        "own-detected-at",
        "status-tuple-key",
        "status-number",
        "status-exits",
        "events-exits",
    ],
)
def test_a_source_that_breaks_the_contract_costs_only_itself(
    mon: Harness, event: str, status: str, reason: str
) -> None:
    """#1460 review (必修 1): an event that cannot be stored as JSON or names the core's
    fields, status lines that are not text, sys.exit() in events() or status(): that
    source gives nothing this poll; the poll's other events, the heartbeat and the wake
    go on, monitor.log has the reason and patrol prints it."""
    text = SOURCE.replace("{EVENT}", event).replace("{STATUS_VALUE}", status)
    if "sys.exit" in event:
        text = text.replace(f"return [{event}]", event)
    if "sys.exit" in status:
        text = text.replace(f"return {status}", status)
    _module(mon, "bad_source", text)
    _sources(mon, ["bad_source", "stock_lab_events"])
    _poll(mon)
    assert _kinds(mon) == GENERIC | {"job_end"}
    assert [e["seq"] for e in _records(mon, "event")] == list(
        range(1, len(_records(mon, "event")) + 1)
    )
    assert _beat(mon)["written_at"] == "2026-10-25T12:00:00Z"
    assert [r for r in _records(mon, "wake") if r["ok"]]
    (line,) = _log(mon, "source_failed")
    assert " bad_source " in line and reason in line, line
    out = _patrol(mon)
    assert "事件來源 bad_source 讀不到：" in out and "某來源" not in out
    assert "排程 daily（monitor 2026-10-25T12:00:00Z）" in out


def test_a_source_that_exits_at_import(mon: Harness) -> None:
    """sys.exit() while the module is imported: in the monitor's poll and in patrol."""
    _module(mon, "exit_source", "import sys\n\nsys.exit(3)\n")
    _sources(mon, ["exit_source", "stock_lab_events"])
    _poll(mon)
    assert _kinds(mon) == GENERIC | {"job_end"}
    assert _beat(mon)["written_at"] == "2026-10-25T12:00:00Z"
    (line,) = _log(mon, "source_failed")
    assert "exit_source SystemExit: 3" in line
    assert "事件來源 exit_source 讀不到：SystemExit: 3" in _patrol(mon)


def test_only_status_raises(mon: Harness) -> None:
    """events() works, status() raises: the source gives neither this poll."""
    text = RAISES.replace('raise OSError("disk gone")', "return [" + GOOD_EVENT + "]")
    text = text.replace('return {"x": "fine"}', 'raise KeyError("tail")')
    _module(mon, "half_source", text)
    _sources(mon, ["stock_lab_events", "half_source"])
    _poll(mon)
    assert _kinds(mon) == GENERIC | {"job_end"}
    (line,) = _log(mon, "source_failed")
    assert "half_source KeyError: 'tail'" in line
    assert "事件來源 half_source 讀不到：KeyError: 'tail'" in _patrol(mon)


def test_a_new_reason_is_logged_again(mon: Harness) -> None:
    """Once per reason: the same reason is not logged twice, another one is."""
    _module(mon, "flaky_source", RAISES)
    _sources(mon, ["flaky_source"])
    _poll(mon)
    _poll(mon, NOW + 60)
    _module(mon, "flaky_source", RAISES.replace("disk gone", "disk is back again"))
    _poll(mon, NOW + 120)
    _poll(mon, NOW + 180)
    lines = _log(mon, "source_failed")
    assert len(lines) == 2
    assert (
        "OSError: disk gone" in lines[0] and "OSError: disk is back again" in lines[1]
    )


def test_a_name_that_is_not_a_module_here(mon: Harness) -> None:
    """A name with no tools/ops/<name>.py is never the standard library's module."""
    _sources(mon, ["json"])
    _poll(mon)
    (line,) = _log(mon, "source_failed")
    assert "json ModuleNotFoundError" in line and "json.py 不存在" in line


def test_the_gh_refused_day_is_one_event(mon: Harness) -> None:
    """The monitor's own refused call (core) and the watchdog's (stock-lab's source) on
    the same Taipei day: one gh_auth event, the monitor's, as before #1460."""
    import importlib
    import sys

    sys.path.insert(0, str(OPS))
    try:
        eq = importlib.import_module("event_queue")
    finally:
        sys.path.remove(str(OPS))
    logs = mon.data / "logs"
    (logs / "watchdog.log").write_text(
        "2026-10-25T11:40:00Z gh_auth_failed exit=1 date=2026-10-25 | HTTP 401\n",
        encoding="utf-8",
    )
    out = eq.record(logs, NOW, None, None, None, gh_refused="HTTP 401: Bad credentials")
    assert out.startswith("new=")
    auth = [e for e in _records(mon, "event") if e["kind"] == "gh_auth"]
    assert [e["id"] for e in auth] == ["gh_auth:2026-10-25"]
    assert auth[0]["summary"].startswith("GitHub 拒絕 monitor 的 gh")


# --- workflow.json event_sources in the three loaders ----------------------------------


def _ops_copy(tmp_path: Path) -> Path:
    ops = tmp_path / "ops"
    ops.mkdir()
    for name in ("workflow.json", "workflow_config.py", "workflow_config.cjs"):
        shutil.copyfile(OPS / name, ops / name)
    return ops


def _py_load(ops: Path):
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "_wc_1460", ops / "workflow_config.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _node_load(ops: Path) -> subprocess.CompletedProcess:
    script = (
        f"const wc = require({json.dumps((ops / 'workflow_config.cjs').as_posix())});"
        "try { process.stdout.write(JSON.stringify(wc.load())); }"
        " catch (e) { process.stdout.write('ERR ' + e.message); }"
    )
    return subprocess.run(
        [NODE, "-e", script], capture_output=True, text=True, encoding="utf-8"
    )


def _write(ops: Path, change) -> None:
    path = ops / "workflow.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def test_the_loaders_read_event_sources(tmp_path: Path) -> None:
    ops = _ops_copy(tmp_path)
    wc = _py_load(ops)
    assert wc.load()["event_sources"] == ["stock_lab_events"]
    # The shell output leaves it out: bash has no use for it.
    assert "event_sources" not in wc.shell(wc.load())
    if NODE:
        run = _node_load(ops)
        assert json.loads(run.stdout)["event_sources"] == ["stock_lab_events"]


def test_the_loaders_go_on_without_event_sources(tmp_path: Path) -> None:
    ops = _ops_copy(tmp_path)
    _write(ops, lambda d: d.pop("event_sources"))
    assert _py_load(ops).load()["event_sources"] == []
    if NODE:
        run = _node_load(ops)
        assert json.loads(run.stdout)["event_sources"] == []


@pytest.mark.parametrize(
    "value",
    ["stock_lab_events", ["stock-lab"], ["a", "a"], [1], ["tools/ops/x"]],
    ids=["not-a-list", "dash", "twice", "number", "path"],
)
def test_the_loaders_refuse_a_bad_event_sources(tmp_path: Path, value) -> None:
    ops = _ops_copy(tmp_path)
    _write(ops, lambda d: d.update(event_sources=value))
    wc = _py_load(ops)
    with pytest.raises(wc.ConfigError, match="event_sources 要是模組名的陣列"):
        wc.load()
    if NODE:
        run = _node_load(ops)
        assert (
            run.stdout.startswith("ERR ")
            and "event_sources 要是模組名的陣列" in run.stdout
        )


# --- the host runner reads the job logs in the scheduler container (#1509) -----------
# MONITOR_RUNNER=launchd (monitor.sh --runner launchd): stock_lab_events.py runs its own
# read in the container (docker exec) and gets the events and status lines back as JSON.
# The fake docker answers ps with one container and runs exec on this checkout's module
# over a fixture directory standing in for the volume's /data/logs.
FAKE_DOCKER = r"""#!/usr/bin/env bash
printf '%s\n' "$*" >>"$FAKE_DIR/docker_calls.log"
mode="$(cat "$FAKE_DIR/docker_mode" 2>/dev/null || echo ok)"
case "$mode" in
  hang) exec sleep 60 ;;
  down) echo "Cannot connect to the Docker daemon at unix:///var/run/docker.sock. Is the docker daemon running?" >&2; exit 1 ;;
esac
case "$1" in
  # A one-off `compose run scheduler …` container is listed first unless filtered out.
  ps)
    [ "$mode" = none ] && exit 0
    case " $* " in *" label=com.docker.compose.oneoff=False "*) ;; *) echo 0ff0ff0ff0ff ;; esac
    echo 4f2a9c1d0e7b ;;
  exec)
    [ "$2" = 4f2a9c1d0e7b ] || { echo "Error response from daemon: No such container: $2" >&2; exit 1; }
    # An image from before #1509: the module has no read entry and prints nothing.
    [ "$mode" = old ] && exit 0
    [ "$mode" = shape ] && { echo '{"events": []}'; exit 0; }
    [ "$3 $4 $5 $6 $7 $8" = "python -X utf8 /app/tools/ops/stock_lab_events.py read /data/logs" ] || exit 2
    exec "$FAKE_PYTHON" -B -X utf8 "$FAKE_OPS/stock_lab_events.py" read "$FAKE_LOGS" "$9" "${10}"
    ;;
esac
"""
ORIGIN = NOW - 3600


def _fake_docker(directory: Path, fake: Path, ops: Path, logs: Path) -> dict:
    """The fake docker in DIRECTORY and the environment it needs."""
    path = directory / "docker"
    path.write_text(FAKE_DOCKER, encoding="utf-8", newline="\n")
    path.chmod(0o755)
    return {
        "FAKE_DIR": fake.as_posix(),
        "FAKE_PYTHON": sys.executable,
        "FAKE_OPS": ops.as_posix(),
        "FAKE_LOGS": logs.as_posix(),
    }


def _source_module():
    sys.path.insert(0, str(OPS))
    try:
        import stock_lab_events
    finally:
        sys.path.remove(str(OPS))
    return stock_lab_events


def _write_logs(logs: Path, files: dict) -> None:
    logs.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        if name.endswith(".gz"):
            (logs / name).write_bytes(gzip.compress(text.encode("utf-8")))
        else:
            (logs / name).write_text(text, encoding="utf-8")


LOG_SETS = {
    "empty": {},
    "daily": {
        "daily-20261024.log.gz": "===== 2026-10-25T10:50:00Z end exit=0 seconds=900\n",
        "daily-20261025.log": "x\n===== 2026-10-25T11:30:00Z end exit=1 seconds=60\n",
    },
    "news": {
        "news-20261025.log": (
            "===== 2026-10-25T10:10:00Z end exit=0 news_llm_exit=1\n"
            "===== 2026-10-25T11:10:00Z end exit=0 news_llm_exit=0\n"
            "===== 2026-10-25T11:20:00Z end exit=2 news_llm_exit=wrapper_error\n"
            "===== 2026-10-25T11:40:00Z end exit=2 news_llm_exit=wrapper_error\n"
            "running, no end line yet\n"
        ),
        "watchdog.log": (
            "2026-10-25T10:00:00Z gh_auth_failed exit=1 date=2026-10-25 | old\n"
            "2026-10-25T11:45:00Z gh_auth_failed exit=1 date=2026-10-25 | 被拒\n"
        ),
    },
    "everything": {
        "daily-20261025.log": "===== 2026-10-25T11:30:00Z end exit=0 seconds=900\n",
        "news-20261024.log.gz": "===== 2026-10-25T11:05:00Z end exit=1\n",
        "news-20261025.log": "===== 2026-10-25T11:55:00Z end exit=1\n",
        "watchdog.log": "2026-10-25T11:45:00Z schedules_ok | 排程正常\n",
    },
}


@pytest.mark.skipif(os.name == "nt", reason="the fake docker is a bash script")
@pytest.mark.parametrize("name", sorted(LOG_SETS))
def test_the_container_read_equals_the_local_read(
    tmp_path: Path, monkeypatch, name: str
) -> None:
    """AC-3: the same logs read here and through the (fake) container give the same
    events (id, kind, ref, summary, tier and the rest) and status lines."""
    logs, fake = tmp_path / "volume", tmp_path / "fake"
    fake.mkdir()
    _write_logs(logs, LOG_SETS[name])
    env = _fake_docker(fake, fake, OPS, logs)
    module = _source_module()
    monkeypatch.delenv("MONITOR_RUNNER", raising=False)
    local = (module.events(logs, ORIGIN, NOW), module.status(logs))
    monkeypatch.setenv("PATH", f"{fake}{os.pathsep}{os.environ['PATH']}")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("MONITOR_RUNNER", "launchd")
    module._read.clear()
    # The host's queue directory has none of the logs: they are read in the container.
    remote = (module.events(tmp_path / "queue", ORIGIN, NOW), module.status(None))
    assert remote == local
    calls = (fake / "docker_calls.log").read_text("utf-8").splitlines()
    assert len(calls) == 2 and calls[0].startswith("ps --filter ")
    assert "label=com.docker.compose.service=scheduler" in calls[0]
    assert calls[1].startswith("exec 4f2a9c1d0e7b python -X utf8 ")


@pytest.mark.skipif(os.name == "nt", reason="the fake docker is a bash script")
@pytest.mark.parametrize(
    ("mode", "reason"),
    [
        ("missing", "docker 找不到"),
        ("down", "docker ps 失敗（exit 1）：Cannot connect to the Docker daemon"),
        ("hang", "docker ps 逾時（1 秒）"),
        ("none", "容器不在（compose project stock-lab 的 scheduler 沒在跑）"),
        ("old", "容器裡的 stock_lab_events.py 是舊版或回的格式不對（沒有輸出）"),
        (
            "shape",
            '容器裡的 stock_lab_events.py 是舊版或回的格式不對（{"events": []}）',
        ),
    ],
)
def test_a_container_that_cannot_answer_costs_this_source_alone(
    mon: Harness, mode: str, reason: str
) -> None:
    """AC-3: docker missing, not answering, slow, no scheduler container or an image
    from before #1509: source_failed with the reason; the GitHub, worktree and session
    events, the heartbeat and the wake as always."""
    logs = mon.data / "logs"
    env = _fake_docker(mon.bin, mon.fake, mon.ops, logs)
    if mode == "missing":
        # Not one on PATH either: a CI runner has a real docker.
        env["STOCK_EVENTS_DOCKER"] = (mon.root / "no-docker" / "docker").as_posix()
    else:
        (mon.fake / "docker_mode").write_text(mode, encoding="utf-8")
    result = mon.run(
        "monitor.sh",
        "--once",
        "--runner",
        "launchd",
        MONITOR_NOW=str(NOW),
        STOCK_EVENTS_DOCKER_TIMEOUT="1",
        **env,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert _kinds(mon) == GENERIC
    assert _beat(mon)["written_at"] == "2026-10-25T12:00:00Z"
    assert _beat(mon)["runner"] == "launchd"
    failed = _log(mon, "source_failed")
    assert len(failed) == 1 and f"stock_lab_events RuntimeError: {reason}" in failed[0]
    assert "wake=sent" in _log(mon, "poll")[0]
    assert f"事件來源 stock_lab_events 讀不到：RuntimeError: {reason}" in _patrol(mon)
    # What the docker calls took and how they ended (#1613).
    calls = _log(mon, "calls")[0]
    assert " source_stock_lab_events=" in calls and calls.count(":failed") == 1
    if mode in CALL_RESULTS:
        name, result = CALL_RESULTS[mode]
        assert re.search(rf" {name}=\d+\.\d\d:{result}\b", calls), calls


CALL_RESULTS = {
    "missing": ("docker_ps", "missing"),
    "down": ("docker_ps", "exit1"),
    "hang": ("docker_ps", "timeout"),
    "old": ("docker_exec", "ok"),
}


@pytest.mark.skipif(os.name == "nt", reason="the fake docker is a bash script")
def test_the_host_runner_records_the_container_logs(mon: Harness) -> None:
    """monitor.sh --runner launchd: the daily end line in the container's volume is a
    job_end event, and patrol prints the status lines it read there."""
    volume = mon.root / "volume"
    _write_logs(
        volume,
        {"daily-20261025.log": "===== 2026-10-25T11:31:00Z end exit=0 seconds=9\n"},
    )
    env = _fake_docker(mon.bin, mon.fake, mon.ops, volume)
    result = mon.run(
        "monitor.sh", "--once", "--runner", "launchd", MONITOR_NOW=str(NOW), **env
    )
    assert result.returncode == 0, result.stdout + result.stderr
    ids = [e["id"] for e in _records(mon, "event")]
    assert "job:daily-20261025.log:2026-10-25T11:31:00Z" in ids
    # The host's own <data>/logs daily log (the fixture's exit=1) is not read.
    assert "job:daily-20261025.log:2026-10-25T11:30:00Z" not in ids
    assert _log(mon, "source_failed") == []
    calls = _log(mon, "calls")[0]
    for name in ("docker_ps", "docker_exec", "source_stock_lab_events"):
        assert re.search(rf" {name}=\d+\.\d\d:ok\b", calls), calls
    assert "排程 daily（monitor 2026-10-25T12:00:00Z）：daily-20261025.log ===== " in (
        _patrol(mon)
    )


def test_the_replay_asks_the_sources_for_their_kinds(tmp_path: Path) -> None:
    """AC-5 (#1432 決定 7587279683): wake_replay.py has stock-lab's job_end tiers from
    stock_lab_events.replay_tier (daily by exit, a news failure repeated within two hours
    is batch); a kind no source knows keeps its stored tier and is counted."""

    def event(seq: int, minute: int, ref: str, summary: str, **extra) -> dict:
        at = f"2026-10-25T{10 + minute // 60:02d}:{minute % 60:02d}:00Z"
        return {
            "type": "event",
            "seq": seq,
            "id": f"x:{seq}",
            "kind": extra.pop("kind", "job_end"),
            "detected_at": at,
            "at": at,
            "ref": ref,
            "summary": summary,
            "url": "",
            **extra,
        }

    rows = [
        event(1, 0, "daily", "daily-1.log 結束 exit=0 seconds=9", tier="urgent"),
        event(2, 1, "daily", "daily-1.log 結束 exit=1 seconds=9", tier="batch"),
        event(3, 2, "news", "news-1.log 結束 exit=0 news_llm_exit=1", tier="batch"),
        event(4, 110, "news", "news-1.log 結束 exit=0 news_llm_exit=1", tier="now"),
        event(5, 112, "news", "news-1.log 結束 exit=1", tier="batch"),
        event(6, 113, "x", "?", kind="someone_elses", tier="batch"),
        event(7, 114, "x", "?", kind="someone_elses"),
        # The report divides by the real wakes: one that covered them all.
        {
            "type": "wake",
            "at": "2026-10-25T12:00:00Z",
            "ok": True,
            "terminal": "t",
            "upto": 7,
            "detail": "sent",
        },
    ]
    queue = tmp_path / "events.jsonl"
    queue.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
        encoding="utf-8",
    )
    out = tmp_path / "replay.md"
    result = subprocess.run(
        [
            sys.executable,
            "-B",
            str(OPS / "wake_replay.py"),
            str(queue),
            "--out",
            str(out),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert result.returncode == 0, result.stderr
    text = out.read_text(encoding="utf-8")
    # urgent: daily exit=1; now: news 3, news 5 (another kind), 7 (none stored);
    # batch: daily exit=0, news 4 (the same failure 108 minutes after 3), 6 (stored).
    assert "- urgent：1" in text and "- now：3" in text and "- batch：3" in text
    assert "照存下分級（沒有就當立即）的事件：2 個（全檔）" in text
    module = _source_module()
    assert module.replay_tier({"kind": "comment"}, {}) is None
