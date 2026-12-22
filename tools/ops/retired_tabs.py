"""Close the Orca tabs of retired coordinators (#1761; docs/ops/MONITOR.md 退役統籌的分頁).

Orca can open a coordinator tab that take_over.sh closed once more, with its session
resumed. agent_guard.cjs refuses such a session's tool calls (#1676); this closes the tab.
The resident monitor (monitor.sh) runs it every poll, in the background.

  retired_tabs.py LOGS [--orca ORCA]

Which session a terminal runs is never read from its title. Claude Code writes
<config>/sessions/<pid>.json (sessionId, procStart) for each running session, and the
environment of that process has the ORCA_TERMINAL_HANDLE of the terminal it runs in. A
process whose start is not procStart is another one with the same pid, and is left out.

A terminal is closed only when all of these hold:
  - every session found in it is in LOGS/retired-coordinators.jsonl, and one is found;
  - none is the session of LOGS/coordinator-heartbeat.json, nor is it that file's terminal;
  - `orca terminal list` has it;
  - no deploy.sh, close_task.sh or dispatch.sh runs under its claude (a coordinator retired
    with --no-old-terminal may still be at work): one that does is only named (busy:), and
    so is one whose processes cannot be read (unread_children:).
The heartbeat or the list missing or unreadable, or no answer from Orca or ps: nothing is
closed. A session of the list whose terminal is not known, and a terminal with an agent whose
session is not known (Codex, say), are only named. The whole tab is closed (--tab) unless
another terminal shares it; the list is then read again, and one still there is a failure.

Prints a line for each terminal closed or not closed after all, and one ("open ...") for
what is only named or why nothing could be judged, when that differs from the last run's
(LOGS/retired-tabs.json). Exit 0; 2 for anything unexpected. The environment ps prints has
tokens in it: only the handle is taken, and no error quotes it.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HEARTBEAT = "coordinator-heartbeat.json"
RETIRED = "retired-coordinators.jsonl"
STATE = "retired-tabs.json"
ID = re.compile(r"[A-Za-z0-9_-]+")
HANDLE = re.compile(r"(?<!\S)ORCA_TERMINAL_HANDLE=(\S+)")
CALL_TIMEOUT = 20
# What must not be cut off half way; end_session.py has the same rule.
KEEP = re.compile(r"(?<![\w.-])(?:deploy|close_task|dispatch)\.sh(?![\w.-])")


class Unread(Exception):
    """Something the judgement needs cannot be read: nothing is closed."""


def _is_id(value) -> bool:
    return isinstance(value, str) and ID.fullmatch(value) is not None


def coordinator(logs: Path) -> tuple[str, str]:
    """The current coordinator's session and terminal."""
    try:
        doc = json.loads((logs / HEARTBEAT).read_text("utf-8"))
        session, handle = doc["session_id"], doc["terminal_handle"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise Unread(f"heartbeat({type(error).__name__})") from None
    if not _is_id(session) or not _is_id(handle):
        raise Unread("heartbeat(fields)")
    return session, handle


def retired_sessions(logs: Path) -> set[str]:
    """The sessions of the retired list; a line that cannot be read is left out."""
    try:
        text = (logs / RETIRED).read_text("utf-8")
    except (OSError, ValueError) as error:
        raise Unread(f"retired_list({type(error).__name__})") from None
    found = set()
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and _is_id(row.get("session_id")):
            found.add(row["session_id"])
    return found


def _call(name: str, argv: list[str], **env: str) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            argv,
            capture_output=True,
            timeout=CALL_TIMEOUT,
            env={**os.environ, **env},
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Unread(f"{name}({type(error).__name__})") from None


def processes(sessions: Path) -> list[tuple[int, str, str]]:
    """(pid, session, handle) of each running Claude Code session; handle "" when unknown."""
    files = {}
    for path in sessions.glob("*.json"):
        try:
            doc = json.loads(path.read_text("utf-8"))
            if path.stem.isdigit() and _is_id(doc["sessionId"]):
                files[path.stem] = (doc["sessionId"], doc["procStart"].split())
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    if not files:
        return []
    # ps exits 1 when one of the pids has ended; those that run are still printed.
    argv = ["ps", "eww", "-o", "pid=,lstart=,command=", "-p", ",".join(files)]
    out = _call("ps", argv, LC_ALL="C", TZ="UTC").stdout.decode("utf-8", "replace")
    found = []
    for line in out.splitlines():
        pid, *rest = line.split(None, 6)
        if len(rest) < 6 or pid not in files:
            continue
        session, start = files[pid]
        if rest[:5] != start:
            continue
        # Two different values: one is text in the command line, and which is not known.
        handles = set(HANDLE.findall(rest[5]))
        handle = handles.pop() if len(handles) == 1 else ""
        found.append((int(pid), session, handle if _is_id(handle) else ""))
    return found


def process_table() -> dict[int, tuple[int, str]]:
    """{pid: (parent, command)} of every process; a failed or empty answer is Unread."""
    done = _call("ps", ["ps", "-axww", "-o", "pid=,ppid=,command="], LC_ALL="C")
    rows = {}
    for line in done.stdout.decode("utf-8", "replace").splitlines():
        parts = line.split(None, 2)
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            rows[int(parts[0])] = (int(parts[1]), parts[2] if parts[2:] else "")
    if done.returncode or not rows:
        raise Unread("ps(table)")
    return rows


def under(pid: int, table: dict[int, tuple[int, str]]) -> list[int]:
    """The pids of everything that runs under pid."""
    found, todo = [], [pid]
    while todo:
        parent = todo.pop()
        children = [p for p, (up, _) in table.items() if up == parent and p != parent]
        found += children
        todo += children
    return found


def held(pids: list[int], session: str) -> str:
    """ "" when nothing under these claudes must be kept, else what to name."""
    try:
        table = process_table()
    except Unread:
        return f"unread_children:{session}"
    if not pids or any(pid not in table for pid in pids):
        return f"unread_children:{session}"
    lines = [table[p][1] for pid in pids for p in under(pid, table)]
    return f"busy:{session}" if any(map(KEEP.search, lines)) else ""


def orca_terminals(orca: str) -> dict[str, dict]:
    done = _call("orca", [orca, "terminal", "list", "--json"])
    try:
        doc = json.loads(done.stdout)
        rows = doc["result"]["terminals"]
        if doc.get("ok") is not True or doc["result"].get("truncated"):
            raise Unread("orca(list)")
        return {row["handle"]: row for row in rows}
    except (ValueError, KeyError, TypeError, AttributeError):
        raise Unread("orca(list)") from None


def judge(
    current: tuple[str, str],
    retired: set[str],
    running: list[tuple[str, str]],
    terminals: dict[str, dict],
) -> tuple[dict[str, str], list[str]]:
    """{handle: session} to close, and what is only named."""
    inside: dict[str, set[str]] = {}
    named = []
    for session, handle in running:
        if handle in terminals:
            inside.setdefault(handle, set()).add(session)
        elif session in retired and session != current[0]:
            named.append(f"no_terminal:{session}")
    close = {
        handle: min(sessions)
        for handle, sessions in inside.items()
        if sessions <= retired and current[0] not in sessions and handle != current[1]
    }
    named += [
        f"no_session:{handle}"
        for handle, row in terminals.items()
        if row.get("agentIdentity") and handle not in inside
    ]
    return close, sorted(named)


def close_terminal(orca: str, handle: str, terminals: dict[str, dict]) -> str:
    """ "" once the terminal is closed and gone from the list, else why not."""
    tab = terminals[handle].get("tabId")
    alone = tab and [r.get("tabId") for r in terminals.values()].count(tab) == 1
    argv = [orca, "terminal", "close", "--terminal", handle, *["--tab"][: bool(alone)]]
    try:
        done = _call("orca", [*argv, "--json"])
        if json.loads(done.stdout).get("ok") is not True:
            return "orca(close)"
        return "still_listed" if handle in orca_terminals(orca) else ""
    except Unread as error:
        return str(error)
    except (ValueError, AttributeError):
        return "orca(close)"


def sweep(logs: Path, sessions: Path, orca: str) -> tuple[list[str], list[str]]:
    """The lines of the terminals closed (or not after all), and what is only named."""
    lines: list[str] = []
    try:
        current, retired = coordinator(logs), retired_sessions(logs)
        found, terminals = processes(sessions), orca_terminals(orca)
        running = [(session, handle) for _, session, handle in found]
        close, named = judge(current, retired, running, terminals)
        for handle, session in close.items():
            # A take-over may have gone on meanwhile: the heartbeat as it is now.
            if session == coordinator(logs)[0] or handle == coordinator(logs)[1]:
                continue
            pids = [pid for pid, _, where in found if where == handle]
            if why := held(pids, session):
                named.append(why)
                continue
            why = close_terminal(orca, handle, terminals)
            what = f"close_failed why={why}" if why else "closed"
            lines.append(f"{what} terminal={handle} session={session}")
        return lines, sorted(named)
    except Unread as error:
        return lines, [f"unread:{error}"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="關掉退役統籌的 Orca 分頁（#1761）")
    parser.add_argument("logs", type=Path)
    parser.add_argument("--orca", default="orca")
    args = parser.parse_args(argv)
    config = os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude"
    lines, named = sweep(args.logs, Path(config) / "sessions", args.orca)
    state = args.logs / STATE
    try:
        before = json.loads(state.read_text("utf-8"))["open"]
    except (OSError, ValueError, KeyError, TypeError):
        before = []
    if named != before:
        lines.append("open " + (" ".join(named) or "none"))
        temporary = state.with_name(f"{STATE}.tmp.{os.getpid()}")
        temporary.write_text(json.dumps({"open": named}) + "\n", encoding="utf-8")
        temporary.replace(state)
    print("\n".join(lines), end="\n" if lines else "")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:  # noqa: BLE001  (its text could quote ps)
        print(f"retired_tabs: {type(error).__name__}", file=sys.stderr)
        sys.exit(2)
