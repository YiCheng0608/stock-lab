"""End the Claude Code session of the old coordinator's terminal before take_over.sh closes it
(#1761; docs/ops/COORDINATOR_REFERENCE.md 接手腳本的步驟).

A tab closed while its claude still has background work is opened again, the session resumed,
when someone next goes to that workspace in Orca (measured 2026-12-23, Orca 1.4.315; --tab
or a TERM to claude makes no difference). A session that ended with /exit first is not.

  end_session.py state HANDLE SESSION [--screen FILE]
                                        prints claude, codex or none: what runs in HANDLE.
                                        With an agent in it and a menu at the end of FILE (an
                                        `orca terminal read --json` answer) it is refused: a
                                        text and Enter would pick what the cursor is on
  end_session.py end HANDLE SESSION [--seconds N]
                                        ends the claude in HANDLE, N seconds (60) at most

SESSION is the old coordinator's, "" when not known; another session's claude is refused. ``end``:
  1. reads the commands under that claude (ps). One that names deploy.sh, close_task.sh or
     dispatch.sh stops it here, /exit not sent: ending the session would cut it off half
     way. The others are printed; they stop with the session.
  2. sends /exit. With background work Claude Code asks first; only its own menu is
     answered: "Background work is running" and an option named "Exit and stop tasks", by
     that option's number, once, after reading the commands again. Any other screen is left
     as it is.
  3. waits until the process table (ps) has the claude's pid no more. A table that cannot be
     read is no answer; the session file is not asked.

Exit 0; 1 with the reason on stderr: what is not known counts as a refusal, never as "none".
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

from retired_tabs import KEEP, Unread, _call, process_table, processes, under

MENU = "Background work is running"
OPTION = re.compile(r"\s*(?:❯\s*)?(\d)\.\s+Exit and stop tasks\s*")
CURSOR = re.compile(r"\s*❯\s*\d\.\s")
# Any menu, known or not, of Claude Code or Codex.
OPEN_MENU = re.compile(
    rf"[\s│|]*[❯›]\s*\d+\.\s|.*(?:{MENU}|enter to confirm|esc to cancel)", re.IGNORECASE
)


class Refused(Exception):
    """The session is not ended; the text says why."""


def _orca(orca: str, *args: str) -> dict:
    done = _call("orca", [orca, "terminal", *args, "--json"])
    try:
        doc = json.loads(done.stdout)
        if doc["ok"] is True:
            return doc["result"]
    except (ValueError, KeyError, TypeError):
        pass
    raise Refused(f"orca terminal {args[0]} 失敗")


def find(orca: str, sessions: Path, handle: str, session: str) -> tuple[str, int]:
    """("claude", pid), ("codex", 0) or ("none", 0) for the terminal."""
    running = processes(sessions)
    here = {pid: name for pid, name, where in running if where == handle}
    if len(here) > 1:
        # A claude that one of them started has the same handle in its environment.
        table = process_table()
        inner = {p for pid in here for p in under(pid, table)}
        here = {pid: name for pid, name in here.items() if pid not in inner}
    if len(here) == 1:
        pid, name = here.popitem()
        if session and name != session:
            raise Refused(f"舊 terminal 裡的 claude 是另一個 session（{name}）")
        return "claude", pid
    if here or session in [s for _, s, _ in running]:
        raise Refused("對不出舊 terminal 裡跑的是哪個 claude 程序")
    try:
        row = _orca(orca, "show", "--terminal", handle)["terminal"]
        agent = row["agentIdentity"] if "agentIdentity" in row else None
        assert row["handle"] == handle
    except (KeyError, TypeError, AssertionError):
        raise Refused("orca terminal show 的回答讀不懂") from None
    if agent == "codex":
        return "codex", 0
    if agent:
        raise Refused(f"舊 terminal 裡有 {agent}，但找不到它的程序")
    return "none", 0


def commands(pid: int) -> list[str]:
    """What runs under the claude; Refused when one must not be cut off."""
    try:
        table = process_table()
    except Unread:
        table = {}
    if pid not in table:
        raise Refused("讀不到舊 claude 的子程序")
    inside = under(pid, table)
    lines = {p: " ".join(table[p][1].split()) for p in inside}
    kept = [line for line in lines.values() if KEEP.search(line)]
    if kept:
        raise Refused(
            "舊統籌的背景還在跑部署、結案或派工，等它跑完再續跑："
            # Its shell's line has the same words after a long preamble.
            + min(kept, key=len)[:300]
        )
    parents = {table[p][0] for p in inside}
    return [line for p, line in lines.items() if p not in parents]


def menu_number(tail: list[str]) -> str | None:
    """The number of "Exit and stop tasks" when the end of the screen is that menu."""
    rows = [row for row in tail if row.strip()][-15:]
    options = [m[1] for m in map(OPTION.fullmatch, rows) if m]
    if len(options) != 1 or not any(MENU in row for row in rows):
        return None
    return options[0] if any(CURSOR.match(row) for row in rows) else None


def no_menu(screen: Path) -> None:
    """Refused when the screen take_over.sh has read ends in a menu, or is not known."""
    try:
        tail = json.loads(screen.read_text("utf-8"))["result"]["terminal"]["tail"]
        rows = [row for row in tail if row.strip()][-15:]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise Refused("舊 terminal 的畫面讀不懂") from None
    if any(map(OPEN_MENU.match, rows)):
        raise Refused("舊 terminal 的選單還開著，要先處理（選一項或按 Esc）再續跑")


def _send(orca: str, handle: str, *args: str) -> None:
    answer = _orca(orca, "send", "--terminal", handle, *args)
    if (answer.get("send") or {}).get("accepted") is not True:
        raise Refused("orca terminal send 沒有 accepted:true")


def end(orca: str, sessions: Path, handle: str, session: str, seconds: int) -> None:
    kind, pid = find(orca, sessions, handle, session)
    if kind != "claude":
        raise Refused(f"舊 terminal 裡不是 claude（{kind}）")
    for line in commands(pid):
        print(f"  | {line[:160]}")
    _send(orca, handle, "--text", "/exit", "--enter")
    deadline, answered = time.monotonic() + seconds, False
    while time.monotonic() < deadline:
        time.sleep(0.5)
        try:
            if pid not in process_table():
                return
        except Unread:
            continue
        if answered:
            continue
        screen = _orca(orca, "read", "--terminal", handle, "--screen", "--limit", "40")
        number = menu_number((screen.get("terminal") or {}).get("tail") or [])
        if number:
            commands(pid)
            _send(orca, handle, "--text", number)
            answered = True
    what = (
        "選了「Exit and stop tasks」"
        if answered
        else "畫面不是認得的背景工作選單，沒有選"
    )
    raise Refused(f"送 /exit 後 {seconds} 秒 claude 還沒結束（{what}）")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="關分頁前先結束舊統籌的 claude（#1761）"
    )
    parser.add_argument("command", choices=("state", "end"))
    parser.add_argument("handle")
    parser.add_argument("session")
    parser.add_argument("--screen", type=Path)
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--orca", default="orca")
    args = parser.parse_args(argv)
    config = os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude"
    sessions = Path(config) / "sessions"
    try:
        if args.command == "state":
            kind = find(args.orca, sessions, args.handle, args.session)[0]
            if args.screen and kind != "none":
                no_menu(args.screen)
            print(kind)
        else:
            end(args.orca, sessions, args.handle, args.session, args.seconds)
        return 0
    except Unread as error:
        print(f"讀不到：{error}", file=sys.stderr)
    except Refused as error:
        print(error, file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
