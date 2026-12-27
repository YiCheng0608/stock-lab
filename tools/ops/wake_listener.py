"""Wake listener of the event monitor (#338, B3): the host end of the container's waker.

A monitor in a container cannot reach Orca, which runs on the host; it is needed only
while the monitor runs there (stock-lab's scheduler container, the backup of the host
runner monitor_runner.sh since #1509, which runs orca itself). This
listener runs on the host, bound to 127.0.0.1 only (Docker Desktop forwards
host.docker.internal there), and answers two requests, each with
``Authorization: Bearer <token>``; a body, if any, is not read:

- ``POST /wake`` (tools/ops/http_wake.sh): wake the coordinator terminal with the local
  Orca CLI.
- ``POST /worktrees`` (tools/ops/http_orca.sh): this project's (#1948) task worktrees' branches and
  folder names (never the whole path, #1799) from the local ``orca worktree list``, in Orca's envelope, for the monitor's slot events. No
  list (orca failed) is an error (502), never an empty list.
- ``POST /terminals`` (tools/ops/http_orca.sh, #873): the engineer terminals of the task
  worktrees and whether each is at a permission or trust menu (``engineer_terminals``),
  for the monitor's engineer_prompt_blocked events; 502 when orca gives no list.
  ``wake_listener.py --terminals`` prints the same answer and exits: monitor.sh on the
  host (with the real orca) reads it that way. On stderr it writes a line
  ``call <name> <seconds> <result>`` for each orca call it made (#1613): name
  terminal_list, repo_list, terminal_show or terminal_read, result ok, timeout, exit<N> (orca's
  exit code), bad (exit 0 without an ok answer) or missing (orca could not be run);
  monitor.sh puts them on its calls line (docs/ops/MONITOR.md 每輪的呼叫耗時).

Text sent into the coordinator terminal is an instruction to Claude, so the request
carries nothing that reaches the terminal: the terminal is the one the coordinator
heartbeat names, the count is read from the queue, and the text is this file's fixed
template. A request without the token, or with another, is refused (401). The token is
the value of the STOCK_WAKE_TOKEN= line of --token-file: the env file the user writes
for compose (#337), so the container and this listener read one value; at least 32
characters.

The wake itself is tools/ops/orca_wake.sh, the waker monitor.sh runs on the host: it
sends only once ``orca terminal wait --for tui-idle`` answers satisfied:true; a terminal
that ended answers that too, and then its send fails (send_failed); a coordinator at a
permission or trust menu is prompt_blocked (#720). Answers of /wake (JSON
{"result": ...}): sent, not_idle, prompt_blocked, send_failed, no_heartbeat (none, or a
handle that is not event_queue's HANDLE: never one starting with "-", which orca would
read as an option), nothing_pending. One request of each kind at a time, and none within
THROTTLE seconds of the last one answered (429 throttled). Requests refused for the
token are answered 401 and logged up to REFUSED_PER_MINUTE in the last 60 seconds, then
429, counted in the next 401's line (held_back=N); a Content-Length that is not a number
of bytes is 400. Each request
is a line in <logs>/wake-listener.log.

The port is held exclusively (no SO_REUSEADDR; SO_EXCLUSIVEADDRUSE on Windows): with
another program on it, the listener exits instead of sharing it.

``GET /health`` needs no token and answers only that this is the listener, so a start
can tell it from another program on the port. The coordinator session starts it with
tools/ops/wake_listener_start.sh (docs/ops/MONITOR.md), which does nothing while one
answers.

Usage: wake_listener.py --token-file F [--data-dir D] [--port P] [--bash B] [--orca O]
       wake_listener.py --terminals [--orca O]
"""

from __future__ import annotations

import argparse
import hmac
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from collections import deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import workflow_config  # noqa: E402
from coordinator_json import (  # noqa: E402
    folder_name,
    orca_repo_id,
    own_rows,
    row_repo,
    task_issue,
)
from event_queue import Queue, _heartbeat  # noqa: E402

WORKFLOW = workflow_config.require()
# This project's repo in `orca repo list` (coordinator_lib.sh ORCA_REPO_KEY).
REPO_KEY = f"github.com/{workflow_config.repo()}"
HOST = "127.0.0.1"
# workflow.json wake_listener_port; --port wins (wake_listener_start.sh passes
# $WAKE_LISTENER_PORT that way).
PORT = WORKFLOW["wake_listener_port"]
TOKEN_KEY = "STOCK_WAKE_TOKEN"
MIN_TOKEN = 32
MAX_BODY = 1024
# Per kind of request: none answered within this many seconds of the last one.
THROTTLE = 30
# orca_wake.sh: a wait (15 s) and a send, each within its call timeout.
WAKE_TIMEOUT = 300
ORCA_TIMEOUT = 120
TEXT = "有 {n} 個事件，請處理佇列：bash tools/ops/patrol.sh（處理完以 --done 標記）"
RESULTS = {0: "sent", 3: "not_idle", 4: "prompt_blocked"}
KINDS = {"/wake": "wake", "/worktrees": "worktrees", "/terminals": "terminals"}
# engineer_terminals: each orca call within this many seconds, all of them within
# TERMINALS_BUDGET (listener_post gives a request 60 seconds). monitor.sh gives
# --terminals 45 seconds (MONITOR_LIST_TIMEOUT): 10 of them are Python's start and
# imports on a host short of memory (#1613 review).
TERMINAL_CALL_TIMEOUT = 15
TERMINALS_BUDGET = 35
# Rows of the rendered screen read for the menu's command.
MENU_ROWS = 60
# Box drawing, stripped from both ends of a screen row before it is read.
MENU_FRAME = "│┃║╭╮╰╯─━═┌┐└┘ \t"
# A row of only these is a rule inside the menu (the command sits between two).
MENU_RULE = set("╌┄┈─━═-")
# The heading Claude Code puts above the command of a permission menu: "Bash command",
# "PowerShell command"; the questions that end a permission or a trust menu.
MENU_HEADING = re.compile(r"^\S.* command$")
MENU_QUESTIONS = ("Do you want to", "Do you trust", "Would you like to", "Trust this")
COMMAND_CHARS = 200
# Refused requests (no token, a wrong one) answered 401 and logged in any 60 seconds;
# past this, 429, counted in the next 401's line.
REFUSED_PER_MINUTE = 10
# GET /health: nothing but who answers (wake_listener_start.sh looks for it).
SERVICE = WORKFLOW["wake_service"]
HEALTH = json.dumps({"result": "ok", "service": SERVICE}).encode()


def read_token(path: Path) -> str:
    """The STOCK_WAKE_TOKEN= value of PATH; the rest of the file is not kept."""
    for line in path.read_text(encoding="utf-8").splitlines():
        key, _, value = line.strip().partition("=")
        if key == TOKEN_KEY:
            token = value.strip().strip("\"'")
            if len(token) >= MIN_TOKEN and token.isascii() and token.isprintable():
                if " " not in token:
                    return token
            break
    raise SystemExit(f"{path}: 沒有 {TOKEN_KEY}=（至少 {MIN_TOKEN} 個字元、不含空白）")


def _orca_json(orca: str, *args: str, timeout: float, calls: list | None = None):
    """The answer of `orca ARGS --json` when it says ok, else None. CALLS, when given,
    gets (name, seconds, result) of the call (#1613): name <ARGS[0]>_<ARGS[1]>, result
    ok, timeout, exit<N>, bad or missing (the module docstring)."""
    started = time.monotonic()
    result = "bad"
    try:
        try:
            done = subprocess.run(
                [orca, *args, "--json"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=max(timeout, 1),
            )
        except subprocess.TimeoutExpired:
            result = "timeout"
            return None
        except (OSError, ValueError):
            result = "missing"
            return None
        if done.returncode != 0:
            result = f"exit{done.returncode}"
        try:
            doc = json.loads(done.stdout.decode("utf-8"))
        except ValueError:
            return None
        if (
            done.returncode != 0
            or not isinstance(doc, dict)
            or doc.get("ok") is not True
        ):
            return None
        result = "ok"
        return doc
    finally:
        if calls is not None:
            calls.append(("_".join(args[:2]), time.monotonic() - started, result))


def menu_command(rows) -> str:
    """The first line of the command a permission menu asks about, read off the rendered
    screen ROWS (#873): the line under the last "<Tool> command" heading before the
    menu's question; a trust menu, or a screen without the heading, gives the question
    itself; "" when no question is on the screen."""
    lines = [r.strip(MENU_FRAME) for r in rows if isinstance(r, str)]
    asked = [i for i, line in enumerate(lines) if line.startswith(MENU_QUESTIONS)]
    if not asked:
        return ""
    question = asked[-1]
    for at in range(question - 1, -1, -1):
        if MENU_HEADING.match(lines[at]):
            body = lines[at + 1 : question]
            # Claude Code 2.1.329 (read 2026-11-20): heading, a tip, the description,
            # then the command between two ╌ rules; without the rules, the first line.
            rules = [i for i, x in enumerate(body) if x and set(x) <= MENU_RULE]
            if rules:
                body = body[rules[0] + 1 :]
            command = next((x for x in body if x and not set(x) <= MENU_RULE), "")
            return command[:COMMAND_CHARS]
    return lines[question][:COMMAND_CHARS]


def _own(rows: list, orca: str, timeout: float, calls: list | None = None):
    """ROWS of Orca's list without the other projects' (own_rows, #1948), or None when
    `orca repo list` does not give this project's id. It is asked only when a row names a
    repo."""
    if not any(isinstance(r, dict) and row_repo(r) for r in rows):
        return rows
    doc = _orca_json(orca, "repo", "list", timeout=timeout, calls=calls)
    repo = orca_repo_id(doc, REPO_KEY) if doc else None
    return own_rows(rows, repo) if repo else None


def _place(row: dict, key: str) -> dict | None:
    """{"branch", KEY: the folder's name} of a row of Orca in a task worktree (#1799),
    else None; KEY, where Orca puts the path, is left out when there is none."""
    path = row.get(key) if isinstance(row.get(key), str) else ""
    branch = row.get("branch") if isinstance(row.get("branch"), str) else ""
    if task_issue(path, branch) is None:
        return None
    folder = folder_name(path)
    return {"branch": branch, **({key: folder} if folder else {})}


def engineer_terminals(orca: str, calls: list | None = None) -> list[dict] | None:
    """The engineer terminals of the task worktrees (#873), each {"handle", "branch",
    "worktreePath", "title", "agentWait", "command"}: the terminals `orca terminal list`
    puts in a task worktree (coordinator_json.task_issue: its folder or its branch, #1799)
    of this project (_own, #1948; of every project when its repo id cannot be read)
    with an agentIdentity (Claude Code runs in it; the bare shell Orca opens in the same
    worktree has none). branch is "" when detached, worktreePath the folder's name alone,
    left out when Orca gives none. agentWait is `orca terminal show`'s,
    read as orca_wake.sh reads the coordinator's (#720): an object at a permission or
    trust menu, null at none, left out when Orca cannot tell or the show failed. At a
    menu, command is its first line (menu_command of `orca terminal read --screen`).
    None when the list cannot be read. CALLS, when given, gets each orca call's (name,
    seconds, result), as _orca_json gives it (#1613)."""
    started = time.monotonic()

    def left() -> float:
        return min(
            TERMINAL_CALL_TIMEOUT, TERMINALS_BUDGET - (time.monotonic() - started)
        )

    doc = _orca_json(orca, "terminal", "list", timeout=left(), calls=calls)
    rows = ((doc or {}).get("result") or {}).get("terminals")
    if not isinstance(rows, list):
        return None
    # Whose they are cannot be told: all of them, as before #1948. An event about another
    # project's engineer is better than none about ours at a menu.
    mine = _own(rows, orca, left(), calls)
    rows = rows if mine is None else mine
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        handle = row.get("handle")
        if not isinstance(handle, str):
            continue
        place = _place(row, "worktreePath")
        if place is None or not row.get("agentIdentity"):
            continue
        entry = {"handle": handle, **place, "title": row.get("title") or ""}
        out.append(entry)
        if left() <= 0:
            continue  # out of time: Orca cannot tell, as with no agentWait
        shown = _orca_json(
            orca,
            "terminal",
            "show",
            f"--terminal={handle}",
            timeout=left(),
            calls=calls,
        )
        terminal = ((shown or {}).get("result") or {}).get("terminal")
        if not isinstance(terminal, dict) or "agentWait" not in terminal:
            continue
        wait = terminal["agentWait"]
        entry["agentWait"] = wait
        if not isinstance(wait, dict):
            continue
        screen = _orca_json(
            orca,
            "terminal",
            "read",
            f"--terminal={handle}",
            "--screen",
            "--limit",
            str(MENU_ROWS),
            timeout=left(),
            calls=calls,
        )
        tail = (((screen or {}).get("result") or {}).get("terminal") or {}).get("tail")
        entry["command"] = menu_command(tail) if isinstance(tail, list) else ""
    return out


class _StderrCalls(list):
    """engineer_terminals' calls for --terminals: each orca call's line written to stderr
    as soon as it ends (#1613 review), so the calls done before monitor.sh's timeout
    kills this process stay in what it reads."""

    def append(self, item) -> None:
        super().append(item)
        name, seconds, result = item
        print(f"call {name} {seconds:.2f} {result}", file=sys.stderr, flush=True)


def terminals_answer(rows: list[dict]) -> str:
    """engineer_terminals' rows in Orca's envelope, as monitor.sh reads them."""
    return json.dumps({"ok": True, "result": {"terminals": rows}}, ensure_ascii=False)


class Waker:
    def __init__(self, logs: Path, bash: str, orca: str) -> None:
        self.logs = logs
        self.bash = bash
        self.orca = orca
        self.script = Path(__file__).resolve().parent / "orca_wake.sh"
        self._locks = {kind: threading.Lock() for kind in KINDS.values()}
        self._answered = {kind: -float(THROTTLE) for kind in KINDS.values()}
        self._refusals = threading.Lock()
        self._refused: deque[float] = deque()  # times of the 401s of the last minute
        self._held_back = 0  # 429s since the last 401

    def refuse(self) -> int:
        """The status of a request refused for its token: 401, or 429 past the limit
        of the last 60 seconds. The 429s are counted in the next 401's line."""
        with self._refusals:
            now = time.monotonic()
            while self._refused and now - self._refused[0] >= 60:
                self._refused.popleft()
            if len(self._refused) >= REFUSED_PER_MINUTE:
                self._held_back += 1
                return 429
            self._refused.append(now)
            held, self._held_back = self._held_back, 0
            self.log("refused reason=token" + (f" held_back={held}" if held else ""))
            return 401

    def answer(self, kind: str) -> tuple[int, str]:
        """(HTTP status, result) of a request of KIND: one at a time, throttled."""
        lock = self._locks[kind]
        if not lock.acquire(blocking=False):
            return 429, "throttled"
        try:
            if time.monotonic() - self._answered[kind] < THROTTLE:
                return 429, "throttled"
            status, result = {
                "wake": self.wake,
                "worktrees": self.worktrees,
                "terminals": self.terminals,
            }[kind]()
            self._answered[kind] = time.monotonic()
            return status, result
        finally:
            lock.release()

    def wake(self) -> tuple[int, str]:
        terminal, _, _ = _heartbeat(self.logs)  # "" unless event_queue's HANDLE
        if not terminal:
            return 200, "no_heartbeat"
        pending = len(Queue(self.logs).pending())
        if not pending:
            return 200, "nothing_pending"
        # Started windowless (pythonw.exe), its console twin reads the orca answers.
        python = Path(sys.executable)
        if python.stem.lower() == "pythonw":
            python = python.with_name("python" + python.suffix)
        env = {**os.environ, "ORCA_EXE": self.orca}
        env.setdefault("STOCK_PYTHON", python.as_posix())
        try:
            code = subprocess.run(
                [self.bash, str(self.script), terminal, TEXT.format(n=pending)],
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=WAKE_TIMEOUT,
            ).returncode
        except (OSError, subprocess.TimeoutExpired):
            code = 1
        result = RESULTS.get(code, "send_failed")
        return 200, f"{result} terminal={terminal} pending={pending}"

    def worktrees(self) -> tuple[int, str]:
        try:
            done = subprocess.run(
                [self.orca, "worktree", "list", "--json"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=ORCA_TIMEOUT,
            )
            doc = json.loads(done.stdout.decode("utf-8"))
            rows = doc["result"]["worktrees"]
            if done.returncode != 0 or doc.get("ok") is not True:
                raise ValueError(doc.get("error"))
            rows = _own(rows, self.orca, ORCA_TIMEOUT)
            if rows is None:
                raise ValueError("orca repo list")
            places = [p for p in (_place(w, "path") for w in rows) if p]
        except Exception:  # no orca, a timeout, an answer that is not a list
            return 502, "orca_failed"
        worktrees = sorted(places, key=lambda p: (p["branch"], p.get("path", "")))
        return 200, json.dumps({"ok": True, "result": {"worktrees": worktrees}})

    def terminals(self) -> tuple[int, str]:
        rows = engineer_terminals(self.orca)
        if rows is None:
            return 502, "orca_failed"
        return 200, terminals_answer(rows)

    def log(self, line: str) -> None:
        at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with open(self.logs / "wake-listener.log", "a", encoding="utf-8") as handle:
            handle.write(f"{at} {line}\n")


def handler(token: str, waker: Waker):
    expected = f"Bearer {token}".encode()

    class Handler(BaseHTTPRequestHandler):
        server_version = SERVICE

        def _send(self, status: int, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _answer(self, status: int, result: str) -> None:
            self._send(status, json.dumps({"result": result}).encode())

        def do_POST(self) -> None:  # noqa: N802 (http.server's name)
            given = (self.headers.get("Authorization") or "").encode()
            if not hmac.compare_digest(given, expected):
                status = waker.refuse()
                result = "unauthorized" if status == 401 else "throttled"
                return self._answer(status, result)
            kind = KINDS.get(self.path)
            if kind is None:
                return self._answer(404, "not_found")
            text = self.headers.get("Content-Length")
            text = "0" if text is None else text.strip()
            if not (text.isascii() and text.isdigit()):  # empty, negative, not a number
                return self._answer(400, "bad_length")
            length = int(text)
            if length > MAX_BODY:
                return self._answer(413, "too_large")
            self.rfile.read(length)  # nothing in it is used
            status, result = waker.answer(kind)
            if kind in ("worktrees", "terminals") and status == 200:
                waker.log(f"{kind} count={result.count('"branch": ')}")
                return self._send(200, result.encode())
            waker.log(f"{kind} result={result}")
            self._answer(status, result.split()[0])

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/health":
                return self._send(200, HEALTH)
            self._answer(405, "method_not_allowed")

        def do_PUT(self) -> None:  # noqa: N802
            self._answer(405, "method_not_allowed")

        do_DELETE = do_PATCH = do_PUT  # noqa: N815

        def log_message(self, *args) -> None:  # the wake log is enough
            pass

    return Handler


class ExclusiveServer(ThreadingHTTPServer):
    """The port to this listener alone: with a second listener, or another program
    on the port, the bind fails rather than share or take it."""

    allow_reuse_address = False
    daemon_threads = True

    def server_bind(self) -> None:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):  # Windows
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--token-file", type=Path)
    parser.add_argument(
        "--terminals",
        action="store_true",
        help="印出 POST /terminals 的回答後結束（monitor.sh 在本機用真的 orca 時讀它，#873）",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=workflow_config.data_dir(),
        help="統籌的資料目錄；佇列與心跳在它的 logs/",
    )
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument(
        "--bash", default=shutil.which("bash") or r"C:\Program Files\Git\bin\bash.exe"
    )
    parser.add_argument(
        "--orca",
        help="本機 Orca CLI（預設 PATH 上的 orca，再來是 Orca 的安裝目錄；"
        "設了 STOCK_WAKE_TEST 時必填，測試不碰真的 Orca）",
    )
    args = parser.parse_args(argv)
    if args.orca is None:
        if os.environ.get("STOCK_WAKE_TEST"):
            raise SystemExit("STOCK_WAKE_TEST：測試要以 --orca 指定假的 orca")
        # Orca's install directory when PATH has none: Windows, then macOS.
        installed = [
            Path(os.environ.get("LOCALAPPDATA", ""))
            / "Programs/orca/resources/bin/orca.exe",
            Path("/Applications/Orca.app/Contents/Resources/bin/orca"),
        ]
        args.orca = shutil.which("orca") or str(
            next((p for p in installed if p.is_file()), installed[0])
        )
    if args.terminals:
        # A command name (orca) as the program to run: orca.cmd on Windows.
        rows = engineer_terminals(shutil.which(args.orca) or args.orca, _StderrCalls())
        if rows is None:
            print("orca terminal list 讀不到", file=sys.stderr)
            return 1
        sys.stdout.reconfigure(encoding="utf-8")
        print(terminals_answer(rows))
        return 0
    if args.token_file is None:
        parser.error("--token-file 必填（--terminals 以外）")
    token = read_token(args.token_file)
    logs = args.data_dir / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    waker = Waker(logs, args.bash, args.orca)
    try:
        server = ExclusiveServer((HOST, args.port), handler(token, waker))
    except OSError as error:
        raise SystemExit(f"{HOST}:{args.port} 綁不到（已被占用？）：{error}")
    waker.log(f"start host={HOST} port={args.port} pid={os.getpid()}")
    print(f"wake listener on {HOST}:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    waker.log("stop")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
