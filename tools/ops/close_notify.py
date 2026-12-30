"""The notice sent once a research Issue is closed (Issue #1918; the steps around it in
docs/ops/COORDINATOR_REFERENCE.md 研究單結案接續).

close_task.sh records that one is owed, the coordinator writes its four fields and sends
it with this script, patrol.sh lists what is not sent yet. workflow.json's close_notify_to
names the recipient; without it nothing here does anything.

File: LOGS/close-notify.jsonl (LOGS is <data>/logs), appended under its own lock as
commitments.py appends (locked, append), one JSON object per line. Each has "type", "key"
(<issue>@<closedAt>: an Issue reopened and closed again is another notice), "at" (UTC ISO)
and "session_id":
  pending   "issue", "closed_at"                      owed (close_task.sh, or add by hand)
  sending   "request_id", "to", "subject", "body"     written before orca is called
  sent      "request_id", "message_id"                it arrived
  failed    "request_id", "reason"                    it did not arrive
  dropped   "reason"                                  the coordinator gave it up

Never twice: the request id is a UUID made here, written down before the first send and
given to every send of that notice as --retry-request; Orca takes one message per id. What
is sent again is the recorded text, byte for byte, never a new id. When the answer of a
send is not a message id, `request-show` tells: completed is sent, absent is failed,
pending or no readable answer leaves it "sending" (the outcome is not known). Tried on
Orca 1.4.322 (#1918 comment 8092545172); an id made by the caller is not in Orca's
documentation, so a new Orca may need trying again. Orca keeps a receipt for 30 days: after
that absent says nothing, and the notice is not sent again.

Usage: close_notify.py COMMAND [--logs DIR] [--session-id ID]
  add ISSUE                 record the notice owed for ISSUE when GitHub says it is closed
                            and has the research label (one gh call); prints one word for
                            close_task.sh's steps, or nothing without a recipient
  send ISSUE [--file FILE]  send it. FILE (UTF-8) has the four fields, each at the start of
                            a line: 結案單：, 結果：, 下一步：, 卡住的事： (無 when there is
                            none). Needed the first time only
  drop ISSUE --reason TEXT  give it up (an outcome that stays unknown)
  patrol NOW                what patrol.sh prints: nothing when no notice is owed
Exit: 0 done, or already sent; 1 not sent (it can be sent again); 2 the file or the
  settings cannot be used; 3 no notice recorded for ISSUE; 4 the outcome is not known, or
  another run is sending it; 64 bad arguments or fields (nothing written).
Test hooks: PATROL_NOW (epoch seconds), CLOSE_NOTIFY_TIMEOUT (seconds per call).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid

import commitments
import slots
import workflow_config

FILE = "close-notify.jsonl"
FIELDS = ("結案單", "結果", "下一步", "卡住的事")
NO_ID = "（沒有讀到 messageId）"
LAST_LINE = "結案先核對在途與額度，有新方向立即在管理 checkout 跑 python3.12 tools/ops/topic_request.py claim --event issue:{key} --owner <對話ID> --note <方向>，只有領取成功才續查。"
# A "sending" younger than this belongs to a run that may still be waiting for orca.
BUSY = 120
SEND_TIMEOUT = 60
SHOW_TIMEOUT = 15
# Orca deletes a completed receipt after 30 days (1.4.322).
RECEIPT_DAYS = 30
COMMAND = "python3.12 tools/ops/close_notify.py"
# What each type has besides type, key and at; a line without them cannot be read.
RECORDS = {
    "pending": ("closed_at",),
    "sending": ("request_id", "to", "subject", "body"),
    "sent": ("request_id",),
    "failed": ("request_id", "reason"),
    "dropped": ("reason",),
}
KEY_RE = re.compile(r"([1-9]\d*)@(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)")
FIELD_RE = re.compile(rf"^({'|'.join(FIELDS)})：", re.M)


class Refused(Exception):
    """Nothing is sent: (exit code, why)."""

    def __init__(self, code: int, why: str) -> None:
        super().__init__(why)
        self.code = code


# --- the file ---------------------------------------------------------------------------


def _valid(record) -> bool:
    if not isinstance(record, dict) or record.get("type") not in RECORDS:
        return False
    names = ("key", "at", *RECORDS[record["type"]])
    if not all(isinstance(record.get(n), str) for n in names):
        return False
    return bool(KEY_RE.fullmatch(record["key"])) and commitments._valid_iso(
        record["at"]
    )


def read(logs: str) -> tuple[dict[str, dict], list[int]]:
    """The notices by key, oldest first, and the numbers of the lines that cannot be read.
    A notice: issue, closed_at, state (the last type; sent stays sent), at, and once a send
    was tried request_id, to, subject, body, first (the first try)."""
    notices: dict[str, dict] = {}
    bad: list[int] = []
    try:
        with open(os.path.join(logs, FILE), "rb") as handle:
            lines = handle.read().split(b"\n")
    except FileNotFoundError:
        return notices, bad
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line.decode("utf-8"))
        except ValueError:
            record = None
        if not _valid(record):
            bad.append(number)
            continue
        issue, closed_at = KEY_RE.fullmatch(record["key"]).groups()
        notice = notices.setdefault(
            record["key"],
            {"key": record["key"], "issue": int(issue), "closed_at": closed_at},
        )
        if notice.get("state") == "sent":
            continue
        if record["type"] == "sending":
            notice.setdefault("first", record["at"])
        notice["state"] = record["type"]
        for name in (
            "at",
            "request_id",
            "to",
            "subject",
            "body",
            "reason",
            "message_id",
        ):
            if name in record:
                notice[name] = record[name]
    return notices, bad


def is_open(notice: dict) -> bool:
    return notice["state"] not in ("sent", "dropped")


class Log:
    """LOGS/close-notify.jsonl for one run: who writes, and when."""

    def __init__(self, logs: str, session: str) -> None:
        self.logs, self.session = logs, session

    def write(self, kind: str, key: str, **fields) -> None:
        """One line; the caller holds the lock."""
        record = {
            "type": kind,
            "key": key,
            **fields,
            "at": commitments.iso(_now()),
            "session_id": self.session or None,
        }
        commitments.append(self.logs, record, FILE)

    def locked(self):
        return commitments.locked(self.logs, FILE)

    def notices(self) -> dict[str, dict]:
        """All of them. A line that cannot be read may hold a request id already used, so
        nothing is sent until it is mended."""
        notices, bad = read(self.logs)
        if bad:
            numbers = "、".join(map(str, bad))
            path = os.path.join(self.logs, FILE)
            raise Refused(2, f"{path} 第 {numbers} 列讀不懂，先修好再送")
        return notices


def _now() -> int:
    return int(os.environ.get("PATROL_NOW") or time.time())


def _age(stamp: str, now: int) -> int:
    return now - commitments._epoch(stamp)


# --- orca and gh ------------------------------------------------------------------------


class NotStarted(Exception):
    """The program never ran, so nothing can have come of the call; str() says why."""


def call(name: str, args: list[str], timeout: float) -> tuple[object, str]:
    """(stdout as JSON or None, why it is None or not a success); NotStarted when NAME did
    not run at all. Its output goes to files and a run past TIMEOUT is ended with its
    children: one that kept a pipe open would hold this script."""
    exe = shutil.which(name)
    if exe is None:
        raise NotStarted(f"找不到 {name}")
    timeout = float(os.environ.get("CLOSE_NOTIFY_TIMEOUT") or timeout)
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        try:
            process = subprocess.Popen(
                [exe, *args],
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=err,
                start_new_session=True,
            )
        except OSError as error:
            raise NotStarted(f"{name} 跑不起來（{error.strerror or error}）") from None
        try:
            code = process.wait(timeout)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except (AttributeError, ProcessLookupError, PermissionError):
                # No process groups (Windows), or it ended just now: macOS then says
                # PermissionError.
                process.kill()
            process.wait()
            return None, f"{name} 超過 {timeout:g} 秒沒有回應"
        out.seek(0)
        err.seek(0)
        text = out.read().decode("utf-8", "replace")
        errors = commitments.one_line(err.read().decode("utf-8", "replace"))
    try:
        answer = json.loads(text)
    except ValueError:
        return None, f"{name} exit {code}：{errors[:200] or '輸出不是 JSON'}"
    if code != 0:
        error = _get(answer, "error", "code")
        return answer, f"{name} exit {code}：{error or errors[:200]}"
    return answer, ""


def _get(node, *path):
    for part in path:
        node = node.get(part) if isinstance(node, dict) else None
    return node


def post(notice: dict) -> tuple[str | None, str]:
    """Send NOTICE's recorded text under its request id: (message id or None, why)."""
    handle, path = tempfile.mkstemp(prefix="close-notify-", suffix=".md")
    try:
        with os.fdopen(handle, "wb") as body:
            body.write(notice["body"].encode("utf-8"))
        args = ["orchestration", "send", "--to", notice["to"], "--type", "handoff"]
        args += ["--subject", notice["subject"], "--body-file", path]
        args += ["--retry-request", notice["request_id"], "--json"]
        answer, why = call("orca", args, SEND_TIMEOUT)
    finally:
        os.unlink(path)
    message = _get(answer, "result", "messageId")
    if _get(answer, "ok") is True and isinstance(message, str) and message:
        return message, ""
    return None, why or "orca 的回應沒有 messageId"


def ask(request_id: str) -> tuple[str, str | None, str]:
    """What Orca has under REQUEST_ID: ("completed", message id or None, ""), ("pending" or
    "absent", None, ""), or ("unknown", None, why) for anything that is not an answer."""
    args = ["orchestration", "request-show", "--request", request_id, "--json"]
    answer, why = call("orca", args, SHOW_TIMEOUT)
    state = _get(answer, "result", "state")
    if why or _get(answer, "ok") is not True:
        return "unknown", None, why or "request-show 沒有回 ok"
    if state not in ("completed", "pending", "absent"):
        return "unknown", None, f"request-show 的 state 讀不懂：{state}"
    message = _get(answer, "result", "receipt", "message", "id")
    return state, message if isinstance(message, str) else None, ""


# --- add --------------------------------------------------------------------------------


def add(log: Log, issue: int) -> int:
    if not workflow_config.require()["close_notify_to"]:
        return 0
    args = ["issue", "view", str(issue), "--repo", workflow_config.repo()]
    try:
        answer, why = call(
            "gh", [*args, "--json", "state,labels,closedAt"], SEND_TIMEOUT
        )
    except NotStarted as error:
        answer, why = None, str(error)
    labels = _get(answer, "labels")
    if why or not isinstance(labels, list):
        raise Refused(1, f"讀不到 #{issue} 的狀態與 label：{why or '回應格式不對'}")
    if slots.RESEARCH_LABEL not in [_get(label, "name") for label in labels]:
        print("close_notify_skipped:not_research")
        return 0
    if _get(answer, "state") != "CLOSED":
        print("close_notify_skipped:issue_open")
        return 0
    key = f"{issue}@{_get(answer, 'closedAt')}"
    if not KEY_RE.fullmatch(key):
        raise Refused(1, f"#{issue} 的 closedAt 讀不懂：{_get(answer, 'closedAt')}")
    with log.locked():
        # A line that cannot be read does not stop this one from being owed.
        if key in read(log.logs)[0]:
            print(f"close_notify_already:{key}")
            return 0
        log.write("pending", key, issue=issue, closed_at=key.partition("@")[2])
    print(f"close_notify_pending:{key}")
    return 0


# --- send -------------------------------------------------------------------------------


def compose(path: str, issue: int, key: str) -> str:
    """The text to send: FILE's four fields and LAST_LINE."""
    try:
        with open(path, encoding="utf-8-sig") as handle:
            text = handle.read().strip()
    except (OSError, UnicodeDecodeError) as error:
        raise Refused(64, f"內容檔讀不到：{error}") from None
    parts = FIELD_RE.split(text)
    names, values = parts[1::2], [v.strip() for v in parts[2::2]]
    problems = []
    if parts[0]:
        problems.append("第一行要是四個標題之一")
    for name in FIELDS:
        if names.count(name) > 1:
            problems.append(f"「{name}：」寫了 {names.count(name)} 次")
        elif name not in names:
            problems.append(f"沒有「{name}：」")
        elif not values[names.index(name)]:
            problems.append(f"「{name}：」是空的（沒有就寫「無」）")
    if not problems:
        value = values[names.index(FIELDS[0])]
        if not re.search(rf"(?:#|/issues/){issue}(?!\d)", value):
            problems.append(f"「{FIELDS[0]}：」沒有寫到 #{issue}")
    if problems:
        raise Refused(64, "沒有送：" + "；".join(problems))
    return f"{text}\n\n{LAST_LINE.format(key=key)}\n"


def pick(notices: dict[str, dict], issue: int) -> dict:
    """The oldest notice of ISSUE still owed, else its latest one."""
    mine = [n for n in notices.values() if n["issue"] == issue]
    if not mine:
        raise Refused(
            3, f"沒有 #{issue} 的待送通知；真的結案了就先補記：{COMMAND} add {issue}"
        )
    return next((n for n in mine if is_open(n)), mine[-1])


def _refuse_busy(notice: dict, now: int) -> None:
    if notice["state"] == "sending" and _age(notice["at"], now) < BUSY:
        raise Refused(
            4,
            f"#{notice['issue']} 在 {BUSY} 秒內才送過、還沒有結果，可能有另一個程序正在送；"
            "過了再跑同一個命令，會先查有沒有送到",
        )


def send(log: Log, issue: int, file: str | None) -> int:
    to = workflow_config.require()["close_notify_to"]
    if not to:
        print("workflow.json 沒有設定 close_notify_to，沒有送")
        return 0
    with log.locked():
        notice = pick(log.notices(), issue)
        if notice["state"] == "sent":
            print(f"#{issue} 已送過，沒有再送：{notice.get('message_id') or NO_ID}")
            return 0
        if notice["state"] == "dropped":
            print(f"#{issue} 已決定不送：{notice['reason']}")
            return 0
        _refuse_busy(notice, _now())
        failed = notice["state"] == "failed"
        tried = "request_id" in notice
        if tried:
            if file:
                print("這則送過，內容沿用紀錄檔的，不讀 --file", file=sys.stderr)
        else:
            if not file:
                raise Refused(64, "第一次送要給 --file <內容檔>")
            notice.update(
                request_id=str(uuid.uuid4()),
                to=to,
                subject=f"{workflow_config.require()['github_repo']} #{issue} 研究單結案",
                body=compose(file, issue, notice["key"]),
            )
        claim(log, notice)

    def again() -> None:
        with log.locked():
            claim(log, notice)

    return settle(log, notice, *deliver(notice, tried, failed, again))


def deliver(notice: dict, tried: bool, failed: bool, again) -> tuple:
    """Send NOTICE, claimed by the caller, at most once: (what Orca has of it, message id
    or None, why). TRIED: it was sent before, so Orca is asked first, and AGAIN() claims it
    once more before it is sent again; FAILED: that try is known not to have arrived.
    topic_request.py sends with it too (#1963)."""
    if tried:
        try:
            state, message, why = ask(notice["request_id"])
        except NotStarted as error:
            # Nothing asked, nothing sent: what was known to have failed still has.
            return "absent" if failed else "unknown", None, str(error)
        if state in ("completed", "unknown"):
            return state, message, why
        if state == "absent" and _expired(notice, _now()):
            why = f"第一次送已超過 {RECEIPT_DAYS} 天，Orca 不再留收據，查不出有沒有送到"
            return "unknown", None, why
        # absent, or pending: Orca restarted before it wrote the outcome down, and only the
        # same request again settles it.
        again()
    try:
        message, why = post(notice)
    except NotStarted as error:
        return "absent", None, str(error)
    if message:
        return "completed", message, ""
    try:
        state, message, unread = ask(notice["request_id"])
    except NotStarted as error:
        state, message, unread = "unknown", None, str(error)
    return state, message, f"{why}；{unread}" if unread else why


def claim(log: Log, notice: dict) -> None:
    names = ("request_id", "to", "subject", "body")
    log.write("sending", notice["key"], **{n: notice[n] for n in names})


def _expired(notice: dict, now: int) -> bool:
    return "first" in notice and _age(notice["first"], now) > RECEIPT_DAYS * 86400


def settle(log: Log, notice: dict, state: str, message: str | None, why: str) -> int:
    """Write down what Orca has of NOTICE, and say it."""
    issue, request_id = notice["issue"], notice["request_id"]
    if state == "completed":
        with log.locked():
            log.write("sent", notice["key"], request_id=request_id, message_id=message)
        print(f"#{issue} 已送到 {notice['to']}：{message or NO_ID}")
        if not message:
            print(
                f"Orca 說 request {request_id} 已完成，收據裡卻讀不到 messageId："
                "Orca 的回應格式可能改了，照 COORDINATOR_REFERENCE「結案通知」重驗",
                file=sys.stderr,
            )
        return 0
    if state == "absent":
        with log.locked():
            log.write("failed", notice["key"], request_id=request_id, reason=why)
        print(
            f"#{issue} 沒有送到（{why}）；補送：{COMMAND} send {issue}", file=sys.stderr
        )
        return 1
    print(
        f"#{issue} 結果不明（{why or 'Orca 還沒記下結果'}）：request {request_id}。"
        f"{BUSY} 秒後再跑 {COMMAND} send {issue}；一直查不出來，先看對方有沒有收到，"
        f"再跑 {COMMAND} drop {issue} --reason <理由>",
        file=sys.stderr,
    )
    return 4


# --- drop and patrol --------------------------------------------------------------------


def drop(log: Log, issue: int, reason: str) -> int:
    if not reason.strip():
        raise Refused(64, "--reason 要寫理由")
    with log.locked():
        notice = pick(log.notices(), issue)
        if not is_open(notice):
            print(f"#{issue} 沒有待送的通知")
            return 0
        _refuse_busy(notice, _now())
        log.write("dropped", notice["key"], reason=commitments.one_line(reason))
    print(f"#{issue} 不送了：{commitments.one_line(reason)}")
    return 0


def patrol(logs: str, now: int) -> list[str]:
    if not workflow_config.require()["close_notify_to"]:
        return []
    notices, bad = read(logs)
    owed = [n for n in notices.values() if is_open(n)]
    lines = [f"待送的結案通知：{len(owed)} 則"] if owed else []
    for n in owed:
        at = commitments.taipei(n["at"])[5:]
        command = f"{COMMAND} send {n['issue']}"
        if n["state"] == "pending":
            closed = commitments.taipei(n["closed_at"])[5:]
            what, command = f"待送（{closed} 結案）", f"{command} --file <內容檔>"
        elif _expired(n, now):
            what = f"查不出有沒有送到（第一次送已超過 {RECEIPT_DAYS} 天）"
            command = f"{COMMAND} drop {n['issue']} --reason <理由>"
        elif n["state"] == "failed":
            what = f"沒有送到（{at}，{commitments.one_line(n['reason'])[:80]}）"
        else:
            what = f"結果不明（{at} 送出）"
        lines.append(f"  #{n['issue']} {what}：{command}")
    path = os.path.join(logs, FILE)
    return lines + [f"結案通知檔第 {number} 列讀不懂（{path}）" for number in bad]


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", newline="\n")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--logs")
    common.add_argument("--session-id")
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("add", "send", "drop", "patrol"):
        sub = commands.add_parser(name, parents=[common])
        sub.add_argument("now" if name == "patrol" else "issue", type=int)
        if name == "send":
            sub.add_argument("--file")
        elif name == "drop":
            sub.add_argument("--reason", required=True)
    try:
        args = parser.parse_args(argv)
    except SystemExit as error:
        return 64 if error.code else 0
    env = os.environ
    session = args.session_id or env.get("CLAUDE_CODE_SESSION_ID")
    logs = args.logs or str(workflow_config.data_dir() / "logs")
    log = Log(logs, session or env.get("CODEX_THREAD_ID") or "")
    try:
        if args.command == "patrol":
            for line in patrol(logs, args.now):
                print(line)
            return 0
        if args.command == "add":
            return add(log, args.issue)
        if args.command == "drop":
            return drop(log, args.issue, args.reason)
        return send(log, args.issue, args.file)
    except Refused as error:
        print(error, file=sys.stderr)
        return error.code
    except TimeoutError as error:
        print(f"結案通知檔被鎖住，未寫入：{error}", file=sys.stderr)
        return 2
    except OSError as error:
        print(f"結案通知檔讀寫失敗：{error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
