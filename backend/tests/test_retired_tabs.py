"""The tabs of retired coordinators (#1761): tools/ops/retired_tabs.py, and monitor.sh running
it. A fake orca keeps its terminals in a JSON file that close changes; a fake ps prints rows."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from test_coordinator_scripts import OPS, Harness
from test_event_monitor import (  # noqa: F401  (mon: fixture)
    _log_lines,
    _resident,
    _stop,
    _wait_for,
    mon,
)

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the fakes are POSIX scripts")

START = "Tue Dec 22 12:15:12 2026"
OTHER_START = "Tue Dec 22 13:00:00 2026"

FAKE_ORCA = """#!{python}
import json, sys
from pathlib import Path
root = Path({root!r})
args = sys.argv[1:]
with open(root / "orca.log", "a") as f:
    f.write(" ".join(args) + "\\n")
state = json.loads((root / "terminals.json").read_text())
if args[:2] == ["terminal", "list"]:
    if state.get("list_fails"):
        print(json.dumps({{"ok": False}})); sys.exit(1)
    print(json.dumps({{"ok": True, "result": {{"terminals": state["rows"],
                      "truncated": state.get("truncated", False)}}}}))
elif args[:2] == ["terminal", "close"]:
    if state.get("close_fails"):
        print(json.dumps({{"ok": False}})); sys.exit(1)
    handle = args[args.index("--terminal") + 1]
    if not state.get("close_does_nothing"):
        state["rows"] = [r for r in state["rows"] if r["handle"] != handle]
        (root / "terminals.json").write_text(json.dumps(state))
    print(json.dumps({{"ok": True, "result": {{}}}}))
else:
    print(json.dumps({{"ok": True, "result": {{}}}}))
"""

FAKE_PS = """#!{python}
import sys
from pathlib import Path
root = Path({root!r})
if (root / "ps_fails").exists():
    sys.exit(1)
if "-axww" in sys.argv:
    if (root / "table_fails").exists():
        sys.exit(1)
    print("    1     0 /sbin/launchd")
    for row in (root / "ps.txt").read_text().splitlines():
        print(row.split()[0], 1, "claude")
    if (root / "children").exists():
        print((root / "children").read_text())
    sys.exit(0)
sys.stdout.write((root / "ps.txt").read_text())
"""


class Host:
    """One host: its Claude Code sessions, its Orca terminals and the coordinator's files."""

    def __init__(self, root: Path, logs: Path, bin_: Path, home: Path) -> None:
        self.root, self.logs, self.bin, self.home = root, logs, bin_, home
        self.sessions = home / ".claude" / "sessions"
        for path in (root, logs, bin_, self.sessions):
            path.mkdir(parents=True, exist_ok=True)
        for name, text in (("tabs-orca", FAKE_ORCA), ("ps", FAKE_PS)):
            (bin_ / name).write_text(text.format(python=sys.executable, root=str(root)))
            (bin_ / name).chmod(0o755)
        self.rows: list[dict] = []
        self.ps: list[str] = []
        self.set()
        self.heartbeat("s-now", "term_now")
        self.retire("s-old", "s-older")
        self.session(10, "s-now", "term_now")
        self.session(20, "s-engineer", "term_engineer")
        self.session(30, "s-user", "term_user")

    def set(self, **state) -> None:
        self.state = state
        text = json.dumps({"rows": self.rows, **state})
        (self.root / "terminals.json").write_text(text)

    def heartbeat(self, session: str, handle: str) -> None:
        doc = {"session_id": session, "terminal_handle": handle}
        doc["written_at"] = "2026-10-25T11:55:00Z"
        (self.logs / "coordinator-heartbeat.json").write_text(json.dumps(doc))

    def retire(self, *sessions: str) -> None:
        rows = [json.dumps({"session_id": s}) + "\n" for s in sessions]
        (self.logs / "retired-coordinators.jsonl").write_text("".join(rows))

    def session(
        self,
        pid: int,
        session: str,
        handle: str | None,
        *,
        tab: str | None = None,
        started: str = START,
        command: str = "claude --resume",
    ) -> None:
        doc = {"pid": pid, "sessionId": session, "procStart": START}
        (self.sessions / f"{pid}.json").write_text(json.dumps(doc))
        env = f" ORCA_TERMINAL_HANDLE={handle}" if handle else ""
        self.ps.append(f"{pid:>5} {started}     {command} TOKEN=secret{env} A=b\n")
        (self.root / "ps.txt").write_text("".join(self.ps))
        if handle:
            self.terminal(handle, tab or f"tab-{handle}")

    def terminal(self, handle: str, tab: str, agent: str | None = "claude") -> None:
        if handle not in [r["handle"] for r in self.rows]:
            row = {"handle": handle, "tabId": tab, "agentIdentity": agent}
            # The title says nothing: every terminal here has the coordinator's.
            self.rows.append({**row, "title": "統籌"})
        self.set(**self.state)

    def run(self) -> list[str]:
        result = subprocess.run(
            [sys.executable, "-X", "utf8", str(OPS / "retired_tabs.py"), str(self.logs)]
            + ["--orca", str(self.bin / "tabs-orca")],
            capture_output=True,
            text=True,
            env={
                "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
                "HOME": str(self.home),
                "PYTHONDONTWRITEBYTECODE": "1",
            },
        )
        assert result.returncode == 0, result.stderr
        assert "secret" not in result.stdout + result.stderr
        return result.stdout.splitlines()

    def closes(self) -> list[str]:
        log = self.root / "orca.log"
        lines = log.read_text().splitlines() if log.exists() else []
        return [x for x in lines if x.startswith("terminal close")]


@pytest.fixture
def host(tmp_path) -> Host:
    return Host(tmp_path / "h", tmp_path / "logs", tmp_path / "bin", tmp_path / "home")


def test_a_retired_session_is_closed_and_nothing_else(host: Host) -> None:
    host.session(40, "s-old", "term_old")
    assert host.run() == ["closed terminal=term_old session=s-old"]
    assert host.closes() == ["terminal close --terminal term_old --tab --json"]
    # Gone: the next round has nothing to do and says nothing.
    (host.sessions / "40.json").unlink()
    assert host.run() == [] and len(host.closes()) == 1


@pytest.mark.parametrize("script", ["deploy.sh", "close_task.sh", "dispatch.sh"])
def test_a_retired_session_with_a_deploy_under_it_is_closed_only_after_it(
    host: Host, script: str
) -> None:
    """--no-old-terminal retires a coordinator that may still be at work."""
    host.session(40, "s-old", "term_old")
    children = host.root / "children"
    children.write_text(f"41 40 /bin/zsh -c eval\n42 41 bash tools/ops/{script} 1")
    assert host.run() == ["open busy:s-old"]
    assert host.run() == [] and host.closes() == []
    # Another session's deploy, and other work under it, keep nothing open.
    children.write_text(f"21 20 bash tools/ops/{script} 1\n42 40 sleep 9")
    assert host.run() == ["closed terminal=term_old session=s-old", "open none"]


def test_a_retired_session_whose_processes_cannot_be_read_stays(host: Host) -> None:
    host.session(40, "s-old", "term_old")
    (host.root / "table_fails").write_text("")
    assert host.run() == ["open unread_children:s-old"] and host.closes() == []


def test_the_coordinator_engineers_and_the_users_sessions_stay(host: Host) -> None:
    assert host.run() == [] and host.closes() == []


def test_the_current_coordinator_stays_even_when_it_is_in_the_list(host: Host) -> None:
    host.retire("s-now", "s-old")
    assert host.run() == [] and host.closes() == []
    # Nor is the heartbeat's terminal closed for another session found in it.
    host.session(40, "s-old", "term_now")
    (host.sessions / "10.json").unlink()
    host.run()
    assert host.closes() == []


def test_a_terminal_with_another_session_beside_the_retired_one_stays(
    host: Host,
) -> None:
    host.session(40, "s-old", "term_user")
    host.run()
    assert host.closes() == []


def test_a_session_whose_terminal_is_not_known_is_only_named(host: Host) -> None:
    host.session(40, "s-old", None)
    host.terminal("term_codex", "tab-codex", "codex")
    host.terminal("term_shell", "tab-shell", None)
    line = "open no_session:term_codex no_terminal:s-old"
    assert host.run() == [line]
    assert host.run() == [], "the same again is not said again"
    assert host.closes() == []


def test_two_handles_in_one_process_are_no_answer(host: Host) -> None:
    text = "claude ORCA_TERMINAL_HANDLE=term_user"
    host.session(40, "s-old", "term_old", command=text)
    host.run()
    assert host.closes() == []


def test_another_process_with_the_same_pid_is_not_the_session(host: Host) -> None:
    host.session(40, "s-old", "term_old", started=OTHER_START)
    assert host.run() == ["open no_session:term_old"]
    assert host.closes() == []


def test_a_shared_tab_loses_only_the_retired_terminal(host: Host) -> None:
    host.session(40, "s-old", "term_old", tab="tab-term_user")
    assert host.run() == ["closed terminal=term_old session=s-old"]
    assert host.closes() == ["terminal close --terminal term_old --json"]


@pytest.mark.parametrize(
    "name", ["coordinator-heartbeat.json", "retired-coordinators.jsonl"]
)
@pytest.mark.parametrize("how", ["missing", "directory", "bytes"])
def test_nothing_is_closed_without_the_heartbeat_or_the_list(
    host: Host, name: str, how: str
) -> None:
    host.session(40, "s-old", "term_old")
    path = host.logs / name
    path.unlink()
    if how == "directory":
        path.mkdir()
    elif how == "bytes":
        path.write_bytes(b"\xff\xfe{")
    (line,) = host.run()
    assert line.startswith("open unread:") and host.closes() == []


@pytest.mark.parametrize(
    "text", ["{}", "[]", '{"session_id": "s-now"}', '{"session_id"']
)
def test_nothing_is_closed_with_half_a_heartbeat(host: Host, text: str) -> None:
    host.session(40, "s-old", "term_old")
    (host.logs / "coordinator-heartbeat.json").write_text(text)
    (line,) = host.run()
    assert line.startswith("open unread:heartbeat") and host.closes() == []


def test_a_bad_line_of_the_list_hides_no_other(host: Host) -> None:
    host.session(40, "s-old", "term_old")
    with (host.logs / "retired-coordinators.jsonl").open("a") as f:
        f.write('{"session_id": 5}\n[]\n{"session_id": "s-eng')
    assert host.run() == ["closed terminal=term_old session=s-old"]


@pytest.mark.parametrize("state", ["list_fails", "truncated"])
def test_nothing_is_closed_without_orcas_whole_list(host: Host, state: str) -> None:
    host.session(40, "s-old", "term_old")
    host.set(**{state: True})
    assert host.run() == ["open unread:orca(list)"] and host.closes() == []


def test_without_ps_nothing_is_closed(host: Host) -> None:
    host.session(40, "s-old", "term_old")
    (host.root / "ps_fails").write_text("")
    host.run()
    assert host.closes() == []


@pytest.mark.parametrize(
    ("state", "why"),
    [("close_fails", "orca(close)"), ("close_does_nothing", "still_listed")],
)
def test_a_close_that_fails_is_said_and_tried_again(
    host: Host, state: str, why: str
) -> None:
    host.session(40, "s-old", "term_old")
    host.set(**{state: True})
    line = f"close_failed why={why} terminal=term_old session=s-old"
    assert host.run() == [line] and host.run() == [line]
    host.set()
    assert host.run() == ["closed terminal=term_old session=s-old"]


# --- monitor.sh --------------------------------------------------------------------------


def _install(h: Harness) -> Host:
    host = Host(h.root / "tabs", h.data / "logs", h.bin, h.home)
    (h.ops / "retired_tabs.py").write_bytes((OPS / "retired_tabs.py").read_bytes())
    host.session(40, "s-old", "term_old")
    return host


def test_the_resident_monitor_closes_it_and_logs_it(mon: Harness) -> None:  # noqa: F811
    host = _install(mon)
    orca = str(host.bin / "tabs-orca")
    proc = _resident(mon, "--orca", orca, "--waker", "none", MONITOR_SLEEP="0.2")
    try:
        _wait_for(lambda: _log_lines(mon, "retired_tabs"), 120)
        _wait_for(lambda: len(_log_lines(mon, "poll")) >= 3, 120)
    finally:
        _stop(proc)
    first = _log_lines(mon, "retired_tabs")[0]
    assert first.endswith("closed terminal=term_old session=s-old"), first
    assert host.closes() == ["terminal close --terminal term_old --tab --json"]
    left = json.loads((host.root / "terminals.json").read_text())["rows"]
    assert [r["handle"] for r in left] == ["term_now", "term_engineer", "term_user"]


@pytest.mark.parametrize("args", [("--once",), ("--once", "--record-only")])
def test_one_poll_of_a_backup_monitor_closes_nothing(
    mon: Harness,  # noqa: F811
    args: tuple,
) -> None:
    host = _install(mon)
    orca = str(host.bin / "tabs-orca")
    result = mon.run("monitor.sh", *args, "--orca", orca, "--waker", "none")
    assert result.returncode == 0, result.stderr
    time.sleep(0.5)
    assert host.closes() == []
