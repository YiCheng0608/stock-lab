"""The request to look for the next research topics (Issue #1963; the steps around it in
docs/ops/COORDINATOR_REFERENCE.md 研究單結案接續, step 3).

When the table of the research list (#1314) has no 候選 row left, patrol.sh lists one
request with its command and the coordinator sends it with this script to workflow.json's
close_notify_to; without that name nothing here does anything. How many research Issues are
open does not matter: the last candidate dispatched is enough.

Asked once per state. The state is the 候選 rows (none, whenever a request is due), the
open research-loop Issues and the newest 決定 of the coordinator on #1314. A request, its
answer, a 回報 and patrol.sh --no-topic change none of the three. Nothing is listed or sent
while somebody is searching (a request sent, or taken up unasked, with no result yet, for
SEARCH seconds; after them it counts as never made), after LIMIT requests on one Taipei
day, or in the daily window (event_queue.in_daily). A request whose outcome is not known
holds back every new one until it is settled, on another day and in another state too. Not
read is never "no candidates".

A search that found nothing covers the state it was asked for and the one it ended in: a
決定 in between (may this be looked up?) asks for no second search. One that ended with a
proposal covers the first only, so refusing the proposal asks again (#1963 8156916500).
Either is recorded after the last 決定 of the round is on #1314: recorded before it, the
next patrol lists a request too early (PR #1964 8158818788).

File: LOGS/topic-request.jsonl (LOGS is <data>/logs), appended under its own lock, one JSON
object per line: "type", "request_id" (a UUID made here), "at" (UTC ISO), "session_id" and
  sending  "state", "to", "subject", "body"   written before orca is called
  sent     "message_id"                       it arrived
  failed   "reason"                           it did not arrive
  taken    "state", "note"                    somebody said they are searching, unasked
  result   "outcome", "text"                  the search ended: "proposal", or "none" with
                                              "end_state", the state as it was then
  dropped  "reason"                           never arrived after all: as if never made
Sent as close_notify.py sends (deliver): every send of a request has the same id and text,
so Orca takes one message; an outcome that is not known is never "sent".

Usage: topic_request.py COMMAND [--logs DIR] [--session-id ID]
  send                  send the request that is due (one gh call: the state as it is now)
  taken --note TEXT     somebody is searching already (one gh call)
  result --none|--proposal --text TEXT
                        the search ended with nothing (one gh call), or with a proposal
  drop --reason TEXT    a request whose outcome stays unknown did not arrive, or one that
                        did not is given up
  patrol NOW            what patrol.sh prints; stdin is the answer of slots.QUERY
Exit: 0 done, or nothing to send; 1 not sent or recorded, try later (GitHub not read, the
  day's limit, the daily window, Orca refused); 2 the file or the settings cannot be used;
  3 no request to end or drop; 4 the outcome (of the last request, for taken) is not
  known, or another run is sending;
  64 bad arguments.
Test hooks: PATROL_NOW (epoch seconds), CLOSE_NOTIFY_TIMEOUT (seconds per call).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import sys
import uuid
from pathlib import Path

import close_notify
import commitments
import slots
import workflow_config
from close_notify import BUSY, NO_ID, Refused
from coordinator_json import coordinator_comment, get
from event_queue import in_daily

FILE = "topic-request.jsonl"
LIST_ISSUE = slots.RESEARCH_LIST_ISSUE
SEARCH = 24 * 3600
LIMIT = 2
COMMAND = "python3.12 tools/ops/topic_request.py"
ENDED = f"{COMMAND} result --none（沒找到）或 --proposal（有提案） --text <一句結果>"
TOPIC_INDEX = Path(__file__).resolve().parents[1] / "research" / "topic_index.py"
HEADER = ["#", "項目", "類型", "依據", "狀態"]
STATES = ("完成", "進行中", "候選", "不做", "等")
_DECISION = re.compile(r"\s*決定[：:（(]")
_COMMENT = re.compile(r"#issuecomment-(\d+)$")
# What each type has besides type, request_id and at; a line without them cannot be read.
RECORDS = {
    "sending": ("to", "subject", "body"),
    "sent": (),
    "failed": ("reason",),
    "taken": ("note",),
    "result": ("outcome", "text"),
    "dropped": ("reason",),
}


PARTS = {"candidates", "research", "decision"}


class Unread(Exception):
    """The state cannot be told; str() says why."""


# --- the state --------------------------------------------------------------------------


def candidates(body: str) -> list[int]:
    """The 候選 rows of the research list, read by topic_index.list_rows. That skips a line
    it does not know, which here would be a candidate missed, so every line of the table
    must be a row of a known state."""
    spec = importlib.util.spec_from_file_location("topic_index", TOPIC_INDEX)
    index = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(index)
    except (OSError, ImportError, SyntaxError) as error:
        raise Unread(f"載入不了 topic_index.py：{error}") from None
    try:
        rows = index.list_rows(body)
    except index.SourceError as error:
        raise Unread(str(error)) from None
    lines = [line.strip() for line in body.splitlines()]
    top = next((i for i, ln in enumerate(lines) if index.cells(ln) == HEADER), None)
    if top is None:
        raise Unread(f"#{LIST_ISSUE} 候選表的表頭不認得")
    table = 0
    while top + 2 + table < len(lines) and lines[top + 2 + table].startswith("|"):
        table += 1
    if table != len(rows):
        raise Unread(f"#{LIST_ISSUE} 候選表有 {table} 列，只讀懂 {len(rows)} 列")
    for row in rows:
        if row["state"] not in STATES:
            raise Unread(f"#{LIST_ISSUE} 第 {row['row']} 項的狀態不認得")
    return sorted(row["row"] for row in rows if row["state"] == "候選")


def list_state(doc) -> dict:
    """{"candidates", "research", "decision"} from the answer of slots.QUERY; Unread when
    any of the three is not there whole."""
    repo = get(doc, "data.repository")
    if not isinstance(repo, dict):
        raise Unread("GitHub 沒讀到")
    threads = get(repo, "issues.nodes") or []
    thread = next((t for t in threads if get(t, "number") == LIST_ISSUE), None)
    if thread is None:
        raise Unread(f"open 的 Issue 裡沒有讀到 #{LIST_ISSUE}")
    body, comments = thread.get("body"), get(thread, "comments.nodes")
    if not isinstance(body, str) or not isinstance(comments, list):
        raise Unread(f"沒讀到 #{LIST_ISSUE} 的本文或留言")
    research = get(repo, "research.nodes")
    numbers = [get(n, "number") for n in research or []]
    if (
        not isinstance(research, list)
        or get(repo, "research.totalCount") != len(numbers)
        or not all(isinstance(n, int) for n in numbers)
    ):
        raise Unread(f"沒讀到全部 {slots.RESEARCH_LABEL} 的單號")
    decision = None
    for comment in comments:
        text = get(comment, "body")
        found = _COMMENT.search(get(comment, "url") or "")
        if not isinstance(text, str) or not found:
            raise Unread(f"#{LIST_ISSUE} 有一則留言讀不懂")
        if _DECISION.match(text.lstrip("\ufeff")) and coordinator_comment(text):
            decision = found[1]
    if decision is None and get(thread, "comments.totalCount") != len(comments):
        raise Unread(
            f"#{LIST_ISSUE} 最新 {len(comments)} 則留言裡沒有統籌的「決定：」，更早的沒讀到"
        )
    return {
        "candidates": candidates(body),
        "research": sorted(numbers),
        "decision": decision,
    }


# --- the file ---------------------------------------------------------------------------


def _valid(record) -> bool:
    if not isinstance(record, dict) or record.get("type") not in RECORDS:
        return False
    names = ("request_id", "at", *RECORDS[record["type"]])
    if not all(isinstance(record.get(n), str) for n in names):
        return False
    states = [record.get("state")] if record["type"] in ("sending", "taken") else []
    if record["type"] == "result":
        if record["outcome"] not in ("none", "proposal"):
            return False
        states = [record.get("end_state")] if record["outcome"] == "none" else []
    if not all(isinstance(state, dict) and PARTS <= set(state) for state in states):
        return False
    return commitments._valid_iso(record["at"])


def read(logs: str) -> tuple[dict[str, dict], list[int]]:
    """The requests by id, oldest first, and the numbers of the lines that cannot be read.
    A request: request_id, kind (the last type; sent goes on to result only, result and
    dropped stay), state, first (the first try), at (when it was last sent or taken), and
    what its lines hold."""
    requests: dict[str, dict] = {}
    bad: list[int] = []
    try:
        with open(os.path.join(logs, FILE), "rb") as handle:
            lines = handle.read().split(b"\n")
    except FileNotFoundError:
        return requests, bad
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line.decode("utf-8"))
        except ValueError:
            record = None
        starts = _valid(record) and record["type"] in ("sending", "taken")
        if not _valid(record) or not (starts or record["request_id"] in requests):
            bad.append(number)
            continue
        request = requests.setdefault(record["request_id"], {"first": record["at"]})
        kind, before = record["type"], request.get("kind")
        if before in ("result", "dropped") or before == "sent" and kind != "result":
            continue
        at = record["at"] if starts or kind == "sent" else request["at"]
        request.update({k: v for k, v in record.items() if k != "type"})
        request.update(kind=kind, at=at)
    return requests, bad


def write(log: tuple[str, str], kind: str, request_id: str, **fields) -> None:
    """One line; the caller holds the lock."""
    logs, session = log
    record = {
        "type": kind,
        "request_id": request_id,
        **fields,
        "at": commitments.iso(close_notify._now()),
        "session_id": session or None,
    }
    commitments.append(logs, record, FILE)


def usable(logs: str) -> dict[str, dict]:
    """The requests; refused while a line cannot be read: it may be one already sent."""
    requests, bad = read(logs)
    if bad:
        numbers = "、".join(map(str, bad))
        path = os.path.join(logs, FILE)
        raise Refused(2, f"{path} 第 {numbers} 列讀不懂，先修好再跑")
    return requests


# --- what is due ------------------------------------------------------------------------


def searching(requests: dict[str, dict], now: int) -> dict | None:
    """The newest request somebody is working on."""
    return next(
        (
            r
            for r in reversed(requests.values())
            if r["kind"] in ("sent", "taken")
            and close_notify._age(r["at"], now) < SEARCH
        ),
        None,
    )


def due(requests: dict[str, dict], state: dict, now: int) -> tuple[str, dict | None]:
    """What to do about STATE: "candidates", "searching", "asked", "daily" (nothing), "limit"
    (nothing today), "again" (the request returned was not seen to arrive: its own id and
    text once more) or "ask". One known not to have arrived is sent again only for the state
    it was written for."""
    if state["candidates"]:
        return "candidates", None
    open_ = searching(requests, now)
    if open_:
        return "searching", open_
    every = list(requests.values())
    unknown = [r for r in every if r["kind"] == "sending"]
    if not unknown and any(
        r["kind"] == "result" and state in (r["state"], r.get("end_state"))
        for r in every
    ):
        return "asked", None
    if in_daily(now):
        return "daily", None
    if unknown:
        return "again", unknown[-1]
    today = commitments.taipei(commitments.iso(now))[:10]
    sent = [
        r
        for r in every
        # One taken up unasked has no text; "result" may have ended either.
        if "body" in r
        and r["kind"] in ("sent", "result")
        and commitments.taipei(r["at"])[:10] == today
    ]
    if len(sent) >= LIMIT:
        return "limit", None
    failed = [r for r in every if r["kind"] == "failed" and r["state"] == state]
    return ("again", failed[-1]) if failed else ("ask", None)


def name() -> str | None:
    to = workflow_config.require()["close_notify_to"]
    return to.removeprefix("bot:") if to else None


def said(kind: str, request: dict | None, now: int) -> str | None:
    """The line for what due() told, or None when there is nothing to say."""
    who, command = name(), f"{COMMAND} send"
    if kind == "searching":
        at = commitments.taipei(request["at"])[5:]
        how = f"已請 {who}" if "body" in request else "已記下有人在找"
        return f"找題中：{how}（{at}），還沒記結果；裁決完、決定都留好了再跑 {ENDED}"
    if kind == "limit":
        return f"找題：#{LIST_ISSUE} 沒有「候選」，今天已請 {LIMIT} 次，隔天再算"
    if kind == "ask":
        return f"要請 {who} 找題（#{LIST_ISSUE} 沒有「候選」）：{command}"
    if kind != "again":
        return None
    at = commitments.taipei(request["at"])[5:]
    if close_notify._expired(request, now):
        why = f"查不出有沒有送到，第一次送已超過 {close_notify.RECEIPT_DAYS} 天"
        command = f"{COMMAND} drop --reason <理由>"
    elif request["kind"] == "failed":
        why = f"上次沒有送到，{at}，{commitments.one_line(request['reason'])[:80]}"
    else:
        why = f"上次結果不明，{at} 送出"
    return f"要請 {who} 找題（{why}）：{command}"


def patrol(logs: str, now: int, answer: str) -> list[str]:
    if not name():
        return []
    requests, bad = read(logs)
    if bad:
        path = os.path.join(logs, FILE)
        numbers = "、".join(map(str, bad))
        return [f"找題請求：判定不了（{path} 第 {numbers} 列讀不懂，修好前不送）"]
    try:
        state = list_state(slots._json(answer))
    except Unread as error:
        return [f"找題請求：判定不了（{error}）"]
    line = said(*due(requests, state, now), now)
    return [line] if line else []


# --- the commands -----------------------------------------------------------------------


def live_state() -> dict:
    """The state on GitHub now: patrol.sh's own query, one call."""
    owner, _, repo = workflow_config.repo().partition("/")
    args = ["api", "graphql", "-f", f"owner={owner}", "-f", f"name={repo}"]
    try:
        # A partial answer comes with exit 1; list_state wants whole what it reads of it.
        answer, why = close_notify.call(
            "gh", [*args, "-f", f"query={slots.QUERY}"], close_notify.SEND_TIMEOUT
        )
    except close_notify.NotStarted as error:
        answer, why = None, str(error)
    try:
        return list_state(answer)
    except Unread as error:
        raise Refused(
            1, f"判定不了，沒有送也沒有記：{error}{why and f'；{why}'}"
        ) from None


def compose(state: dict) -> dict[str, str]:
    research = "、".join(f"#{n}" for n in state["research"]) or "沒有"
    decision = "沒有"
    if state["decision"]:
        url = f"{workflow_config.repo_url()}/issues/{LIST_ISSUE}"
        decision = f"{url}#issuecomment-{state['decision']}"
    return {
        "subject": f"{workflow_config.require()['github_repo']} #{LIST_ISSUE} 請找下一批研究題目",
        "body": (
            f"#{LIST_ISSUE} 已經沒有「候選」，請獨立查重、提下一批研究題目。\n\n"
            f"進行中的研究單：{research}\n"
            f"#{LIST_ISSUE} 最新的決定：{decision}\n\n"
            "開始查之前先回題目，等對方說有沒有人在查。查重、開單前四項與登記標準照舊，"
            "派工只由統籌做。\n"
            "找完請回一則：合格的題目；沒有的話，列試過的題目、不開的原因與重開條件。\n"
        ),
    }


def send(log: tuple[str, str]) -> int:
    to = workflow_config.require()["close_notify_to"]
    state = live_state()
    now = close_notify._now()
    with commitments.locked(log[0], FILE):
        kind, request = due(usable(log[0]), state, now)
        if kind in ("limit", "daily"):
            why = said(kind, None, now) or "daily 時段不請，過後再跑"
            raise Refused(1, f"沒有送：{why}")
        if kind == "candidates":
            rows = "、".join(map(str, state["candidates"]))
            print(f"不用送：#{LIST_ISSUE} 還有候選（第 {rows} 項）")
            return 0
        if kind in ("searching", "asked"):
            why = said(kind, request, now) or "這個狀態已經請過，也有結果了"
            print(f"沒有再送：{why}")
            return 0
        tried, failed = kind == "again", False
        if tried:
            _refuse_busy(request, now)
            failed = request["kind"] == "failed"
        else:
            request = {"request_id": str(uuid.uuid4()), "to": to, "state": state}
            request.update(compose(state))
        claim(log, request)

    def again() -> None:
        with commitments.locked(log[0], FILE):
            claim(log, request)

    outcome, message, why = close_notify.deliver(request, tried, failed, again)
    return settle(log, request, outcome, message, why)


def _refuse_busy(request: dict, now: int) -> None:
    if request["kind"] == "sending" and close_notify._age(request["at"], now) < BUSY:
        raise Refused(
            4,
            f"{BUSY} 秒內才送過、還沒有結果，可能有另一個程序正在送；過了再跑同一個命令，"
            "會先查有沒有送到",
        )


def claim(log: tuple[str, str], request: dict) -> None:
    names = ("state", "to", "subject", "body")
    write(log, "sending", request["request_id"], **{n: request[n] for n in names})


def settle(log, request: dict, outcome: str, message: str | None, why: str) -> int:
    """Write down what Orca has of REQUEST, and say it."""
    request_id = request["request_id"]
    if outcome == "completed":
        with commitments.locked(log[0], FILE):
            write(log, "sent", request_id, message_id=message)
        print(f"找題請求已送到 {request['to']}：{message or NO_ID}")
        return 0
    if outcome == "absent":
        with commitments.locked(log[0], FILE):
            write(log, "failed", request_id, reason=why)
        print(f"找題請求沒有送到（{why}）；補送：{COMMAND} send", file=sys.stderr)
        return 1
    print(
        f"找題請求結果不明（{why or 'Orca 還沒記下結果'}）：request {request_id}。"
        f"{BUSY} 秒後再跑 {COMMAND} send；一直查不出來就問對方：有收到，等有結果就跑 "
        f"{ENDED}；沒收到就跑 {COMMAND} drop --reason <理由>",
        file=sys.stderr,
    )
    return 4


def _said(text: str, option: str) -> str:
    text = commitments.one_line(text)
    if not text:
        raise Refused(64, f"{option} 不能是空的")
    return text


def taken(log: tuple[str, str], note: str) -> int:
    note, state = _said(note, "--note"), live_state()
    now = close_notify._now()
    with commitments.locked(log[0], FILE):
        requests = usable(log[0])
        open_ = searching(requests, now)
        if open_:
            print(f"沒有再記：{said('searching', open_, now)}")
            return 0
        if any(r["kind"] == "sending" for r in requests.values()):
            # A second record would leave that request to be sent again once this one ends.
            raise Refused(
                4,
                f"沒有記：上次的請求結果不明。對方有收到，就等有結果再跑 {ENDED}；"
                f"沒收到就先跑 {COMMAND} drop --reason <理由>，再記一次",
            )
        write(log, "taken", str(uuid.uuid4()), state=state, note=note)
    print(f"已記下有人在找題：{note}")
    return 0


def _unended(requests: dict[str, dict], now: int) -> dict:
    """The request a result is of: the newest of the last SEARCH seconds, else the newest."""
    left = [r for r in requests.values() if r["kind"] in ("sent", "taken", "sending")]
    if not left:
        raise Refused(3, "沒有還沒記結果的找題請求")
    fresh = [r for r in left if close_notify._age(r["at"], now) < SEARCH]
    return (fresh or left)[-1]


def result(log: tuple[str, str], outcome: str, text: str) -> int:
    text, fields = _said(text, "--text"), {}
    if outcome == "none":
        fields["end_state"] = live_state()
    with commitments.locked(log[0], FILE):
        request = _unended(usable(log[0]), close_notify._now())
        write(
            log, "result", request["request_id"], outcome=outcome, text=text, **fields
        )
    how = f"送給 {request['to']} " if "to" in request else "記下有人在找"
    print(
        f"已記下結果（{'沒找到' if outcome == 'none' else '有提案'}）：{text}"
        f"（記到 {commitments.taipei(request['at'])} {how}的那一次）"
    )
    return 0


def drop(log: tuple[str, str], reason: str) -> int:
    """The request of unknown outcome; without one, all known not to have arrived."""
    reason = _said(reason, "--reason")
    with commitments.locked(log[0], FILE):
        every = list(usable(log[0]).values())
        found = [r for r in every if r["kind"] == "sending"][-1:]
        found = found or [r for r in every if r["kind"] == "failed"]
        if not found:
            raise Refused(3, "沒有結果不明或沒送到的找題請求")
        for request in found:
            _refuse_busy(request, close_notify._now())
            write(log, "dropped", request["request_id"], reason=reason)
    print(f"已記下沒有送到，可以重新請：{reason}")
    return 0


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
    commands.add_parser("send", parents=[common])
    for command, option in (
        ("taken", "--note"),
        ("result", "--text"),
        ("drop", "--reason"),
    ):
        sub = commands.add_parser(command, parents=[common])
        sub.add_argument(option, dest="text", required=True)
        if command == "result":
            how = sub.add_mutually_exclusive_group(required=True)
            for outcome in ("none", "proposal"):
                how.add_argument(
                    f"--{outcome}", dest="outcome", action="store_const", const=outcome
                )
    commands.add_parser("patrol", parents=[common]).add_argument("now", type=int)
    try:
        args = parser.parse_args(argv)
    except SystemExit as error:
        return 64 if error.code else 0
    env = os.environ
    session = args.session_id or env.get("CLAUDE_CODE_SESSION_ID")
    logs = args.logs or str(workflow_config.data_dir() / "logs")
    log = (logs, session or env.get("CODEX_THREAD_ID") or "")
    try:
        if args.command == "patrol":
            answer = sys.stdin.buffer.read().decode("utf-8", "replace")
            for line in patrol(logs, args.now, answer):
                print(line)
            return 0
        if not name():
            print("workflow.json 沒有設定 close_notify_to，沒有送也沒有記")
            return 0
        if args.command == "send":
            return send(log)
        if args.command == "taken":
            return taken(log, args.text)
        if args.command == "result":
            return result(log, args.outcome, args.text)
        return drop(log, args.text)
    except Refused as error:
        print(error, file=sys.stderr)
        return error.code
    except TimeoutError as error:
        print(f"找題請求檔被鎖住，未寫入：{error}", file=sys.stderr)
        return 2
    except OSError as error:
        print(f"找題請求檔讀寫失敗：{error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
