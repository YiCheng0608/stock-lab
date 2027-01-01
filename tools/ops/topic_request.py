"""The request to look for the next research topics (Issue #1963, #1969; the steps around it
in docs/ops/COORDINATOR_REFERENCE.md 找題請求).

With fewer than two candidates and an open slot, patrol first offers a local screen
(#2003). Its claim expires after ACCEPT, with one retry per mechanism. It cannot spend
external search classes, replace a pending batch or create a research Issue.

When the table of the research list (#1314) has no 候選 row left, patrol.sh can list one
request with its command and the coordinator sends it with this script to workflow.json's
close_notify_to; without that name nothing here does anything. How many research Issues are
open does not matter: the last candidate dispatched is enough.

Asked once per state and Taipei day. The state is the 候選 rows (none, whenever a request is
due), the open research-loop Issues and the newest 決定 of the coordinator on #1314. A
request, its answer, a 回報 and patrol.sh --no-topic change none of the three. A search that
has ended covers, for the day its result is recorded, the state it was asked for; one that
found nothing also the state it ended in: a 決定 in between (may this be looked up?) asks
for no second search. A refused proposal asks again (#1963 8156916500). Either is recorded
after the last 決定 of the round is on #1314 (PR #1964 8158818788).

A coordinator can claim exploration independently of the message budget (#1989).
An exploration without a viable mechanism must name a blocker and a timed restart.
Every result says what the round really looked up (0 to ROUND classes, searched and
screened) and the next batch: data, gap, owner and when it is taken up, or why there is
none. Once that time has come and nobody took it up, it is asked for in the same state too.
The same data and gap as an earlier round need a new basis (A, B, A in turn is no search).

Nothing is listed or sent while somebody is searching (taken up unasked, or a request the
other side accepted, with no result yet, for SEARCH seconds; after them it counts as never
made), while a request sent waits for that answer (for SEARCH seconds too; after ACCEPT
patrol.sh says nobody took it up, and the coordinator may with taken), after LIMIT requests
or CLASSES classes on one Taipei day, or in the daily window (event_queue.in_daily). A
request whose outcome is not known holds back every new one until it is settled, on another
day and in another state too. Not read is never "no candidates".

The monitor wakes the coordinator (wake(), event_queue.topic_events, kind topic_due) with no
gh call of its own: it judges the file and the state as patrol.sh or a command here last
read it, LOGS/topic-state.json {"at", "state", "unread", "seen"} (state null and why when
GitHub was not read: then nobody is woken). "seen" is {"candidates" (any), "research",
"since"}: since when what was read has had these two, over reads that failed (#1991).

File: LOGS/topic-request.jsonl (LOGS is <data>/logs), appended under its own lock, one JSON
object per line: "type", "request_id" (a UUID made here), "at" (UTC ISO), "session_id" and
  sending  "state", "to", "subject", "body"   written before orca is called
  sent     "message_id"                       it arrived
  failed   "reason"                           it did not arrive
  accepted "note"                             the other side said they take it up
  taken    "state", "note"                    somebody said they are searching, unasked
  result   "outcome", "text"                  the search ended: "proposal", or "none" with
                                              "end_state", the state as it was then
  dropped  "reason"                           never arrived after all: as if never made
Since #1969 also (an older line has none of them and is read as ever; its classes are "沒有
記", never 0):
  sending, taken  "batch"                     the next batch of the round before, if any
  result   "searched", "searched_on"          the classes, and the Taipei day they count for
           "data", "gap"                      what this round was about
           "next" {"data", "gap", "owner", "at", "basis"} or "no_next" (the reason)
Since #1981, claimed accepted/taken records include "event" and "owner". Since #1989 a result
with "outcome" none may have "blocked", what stops the search until the time of its "next".
Sent as close_notify.py sends (deliver): every send of a request has the same id and text,
so Orca takes one message; an outcome that is not known is never "sent".

Usage: topic_request.py COMMAND [--logs DIR] [--session-id ID]
  send                  send the request that is due (one gh call: the state as it is now)
  accept [--note TEXT]  the other side said they take the request up (no gh call)
  claim --event KEY --owner CHAT --note TEXT  reserve once before searching; use result --request-id ID
  taken [--owner CHAT] --note TEXT     somebody is searching already, or the coordinator takes up a
                        request nobody accepted (one gh call)
  result --none|--proposal --text TEXT [--request-id ID] (required for claim)
         --searched CLASS (1 to 3 times) [--searched-on YYYY-MM-DD] | --searched-none
         --next-data D --next-gap G --next-owner WHO --next-at 2026-12-30T13:00+08:00
         (or now for the same claimant; 60 days ahead at most) [--next-basis WHY] | --no-next REASON
         [--data D --gap G] [--blocked WHY]
                        the search ended with nothing (one gh call), or with a proposal.
                        --searched-on: the day of a round that went past midnight, default
                        today. --data and --gap: what this round was about, left out when
                        it was the batch the request named. --blocked (with --none and
                        a --next-at to come): nothing to look at before that time. An
                        exploration with nothing needs it; one whose topic is a 候選
                        of #1314 by now ends with --proposal and --no-next, or with the
                        next batch claim printed. The same data and gap again need no
                        --next-basis when that batch is only kept as it was, or was due
                        and is put off (--blocked, --searched-none)
  drop --reason TEXT    a request whose outcome stays unknown did not arrive, or one that
                        did not is given up
  patrol NOW            what patrol.sh prints; stdin is the answer of slots.QUERY
Exit: 0 done, or nothing to send; 1 not sent or recorded, try later (GitHub not read, the
  day's limits, the daily window, Orca refused); 2 the file or the settings cannot be used;
  3 already claimed, mismatched owner/id or no request to accept, end or drop; 4 the outcome (of the last request, for taken) is not
  known, or another run is sending;
  64 bad arguments (nothing written).
Test hooks: PATROL_NOW (epoch seconds), CLOSE_NOTIFY_TIMEOUT (seconds per call).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shlex
import sys
import unicodedata
import uuid
from datetime import date, datetime
from pathlib import Path

import close_notify
import commitments
import slots
import workflow_config
from close_notify import BUSY, NO_ID, Refused
from coordinator_json import coordinator_comment, get
from event_queue import in_daily

FILE = "topic-request.jsonl"
STATE = "topic-state.json"
LIST_ISSUE = slots.RESEARCH_LIST_ISSUE
SEARCH = 24 * 3600
ACCEPT = 2 * 3600
LIMIT = 2
CLASSES = 6
ROUND = 3
AHEAD = 60 * 24 * 3600
COMMAND = "python3.12 tools/ops/topic_request.py"
ACCEPT_HINT = (
    f"對方附領取編號就不用記，未附請先確認領取，只有舊版對話才跑 {COMMAND} accept"
)
ENDED = (
    f"{COMMAND} result --none（沒找到）或 --proposal（有提案） --text <一句結果>，"
    "再加實查類別與下一批（寫法見 result --help）"
)
RESULT_HELP = {
    "--next-data": "下一批的資料",
    "--next-gap": "下一批的缺口",
    "--next-owner": "下一批的負責人",
    "--next-at": "下一批的接手時間，原對話立即續領填 now，指定時間例如 2026-12-30T13:00+08:00，"
    f"最晚 {AHEAD // 86400} 天以後",
    "--next-basis": "重提查過的同一組時的新依據",
    "--no-next": "沒有下一批的理由，含重開條件與最早日期",
    "--data": "這一輪查的資料；接的是指定的下一批時可以省略",
    "--gap": "這一輪查的缺口，和 --data 一起寫",
}
PROPOSED = (
    "有題目、已寫成「候選」就用 --proposal --no-next <理由>"
    "（領取時印了原定的下一批就改成照抄那四欄）"
)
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
    "accepted": ("note",),
    "taken": ("note",),
    "result": ("outcome", "text"),
    "dropped": ("reason",),
}


# The kinds that did not arrive, and those a result can end.
_NEVER = ("failed", "dropped")
_UNENDED = ("sent", "accepted", "taken", "sending")
PARTS = {"candidates", "research", "decision"}
BATCH = ("data", "gap", "owner", "at")


class Unread(Exception):
    """The state cannot be told; str() says why."""


# --- the state --------------------------------------------------------------------------


def inventory(body: str) -> dict:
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
    cells = index.directions(rows)
    known = any(
        "【同持期三榜：" in row["item"]
        or "第一批歷史初篩" in row["item"]
        or row["type"] == "初篩"
        for row in rows
    )
    return {
        "candidates": sorted(row["row"] for row in rows if row["state"] == "候選"),
        **({"cells": cells} if cells or known else {}),
    }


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
        **inventory(body),
        "research": sorted(numbers),
        "decision": decision,
    }


# --- the file ---------------------------------------------------------------------------


def _batch(value) -> bool:
    return (
        isinstance(value, dict)
        and all(isinstance(value.get(n), str) for n in BATCH)
        and isinstance(value.get("basis", ""), str)
        and commitments._valid_iso(value["at"])
    )


def _day(text) -> bool:
    try:
        return date.fromisoformat(text).isoformat() == text
    except (TypeError, ValueError):
        return False


def _added(record: dict) -> bool:
    """The fields of #1969: a line may lack them, not have them wrong."""
    searched = record.get("searched", [])
    return (
        (
            "event" not in record
            or all(
                isinstance(record.get(k), str) and record[k] for k in ("event", "owner")
            )
        )
        and (
            "blocked" not in record
            or (
                isinstance(record["blocked"], str)
                and record["blocked"].strip()
                and "next" in record
                and "end_state" in record
            )
        )
        and isinstance(searched, list)
        and all(isinstance(c, str) for c in searched)
        and ("searched" not in record or _day(record.get("searched_on")))
        and all(_batch(record[n]) for n in ("batch", "next") if n in record)
        and all(isinstance(record.get(n, ""), str) for n in ("data", "gap", "no_next"))
    )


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
    return commitments._valid_iso(record["at"]) and _added(record)


def read(logs: str) -> tuple[dict[str, dict], list[int]]:
    """The requests by id, oldest first, and the numbers of the lines that cannot be read.
    A request: request_id, kind (the last type; sent goes on to accepted and result only,
    accepted to result, result and dropped stay), state, first (the first try), at (when it
    was last sent or taken), accepted and ended (when, if so), line and ended_line (of the
    file), and what its lines hold."""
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
        request = requests.setdefault(
            record["request_id"], {"first": record["at"], "line": number}
        )
        kind, before = record["type"], request.get("kind")
        if (
            before in ("result", "dropped")
            or before == "sent"
            and kind not in ("accepted", "result")
            or before == "accepted"
            and kind != "result"
        ):
            continue
        at = record["at"] if starts or kind == "sent" else request["at"]
        request.update({k: v for k, v in record.items() if k != "type"})
        request.update(kind=kind, at=at)
        if kind == "accepted":
            request["accepted"] = record["at"]
        elif kind == "result":
            request.update(ended=record["at"], ended_line=number)
    return requests, bad


def _record(log: tuple[str, str], kind: str, request_id: str, **fields) -> dict:
    return {
        "type": kind,
        "request_id": request_id,
        **fields,
        "at": commitments.iso(close_notify._now()),
        "session_id": log[1] or None,
    }


def write(log: tuple[str, str], kind: str, request_id: str, **fields) -> None:
    """One line; the caller holds the lock."""
    commitments.append(log[0], _record(log, kind, request_id, **fields), FILE)


def usable(logs: str) -> dict[str, dict]:
    """The requests; refused while a line cannot be read: it may be one already sent."""
    requests, bad = read(logs)
    if bad:
        numbers = "、".join(map(str, bad))
        path = os.path.join(logs, FILE)
        raise Refused(2, f"{path} 第 {numbers} 列讀不懂，先修好再跑")
    return requests


# --- what is due ------------------------------------------------------------------------


def _taipei_day(stamp: str) -> str:
    return commitments.taipei(stamp)[:10]


def _held_for(request: dict, now: int) -> float:
    """Seconds since somebody began on REQUEST, or it was sent."""
    return close_notify._age(request.get("accepted", request["at"]), now)


def _not_over(requests: dict[str, dict]) -> list[dict]:
    """The requests, newest first, but for one sent and taken up by nobody once a later
    search began: that is over, and has no result of its own."""
    later, out = False, []
    for r in reversed(requests.values()):
        if not (later and r["kind"] == "sent"):
            out.append(r)
        later = later or r["kind"] in ("taken", "accepted", "result")
    return out


def open_request(requests: dict[str, dict], now: int) -> dict | None:
    """The newest request somebody is working on (taken, accepted) or that waits to be
    accepted (sent)."""
    kinds = ("taken", "accepted", "sent")
    return next(
        (
            r
            for r in _not_over(requests)
            if r["kind"] in kinds
            and _held_for(r, now) < (ACCEPT if _screen(r) else SEARCH)
        ),
        None,
    )


def last_round(requests: dict[str, dict]) -> dict | None:
    """The last external round. Local screens cannot replace its restart."""
    ended = [
        r
        for r in requests.values()
        if r["kind"] == "result" and not _screen(r) and not r.get("separate")
    ]
    return max(ended, key=lambda r: r["ended_line"], default=None)


def planned(requests: dict[str, dict], now: int) -> dict | None:
    """The round whose next batch nobody has taken up yet: no request since, but for one
    that did not arrive or that ran out (SEARCH)."""
    last = last_round(requests)
    if last is None or "next" not in last:
        return None
    for r in requests.values():
        if (
            _screen(r)
            or r.get("separate")
            or r["line"] < last["ended_line"]
            or r["kind"] in _NEVER
        ):
            continue
        if r["kind"] == "sending" or _held_for(r, now) < SEARCH:
            return None
    return last


def _come(round_: dict | None, now: int) -> bool:
    return round_ is not None and commitments._epoch(round_["next"]["at"]) <= now


def used(requests: dict[str, dict], day: str) -> dict[str, int]:
    """What DAY (Taipei) has had: requests sent, classes looked up, and the rounds that do
    not say how many (from before #1969)."""
    out = {"sent": 0, "classes": 0, "unsaid": 0}
    for r in requests.values():
        # One taken up unasked has no text; "result" may have ended either.
        if "body" in r and r["kind"] in ("sent", "accepted", "result"):
            out["sent"] += _taipei_day(r["at"]) == day
        if r["kind"] != "result":
            continue
        if "searched" in r:
            out["classes"] += len(r["searched"]) * (r["searched_on"] == day)
        else:
            out["unsaid"] += _taipei_day(r["ended"]) == day
    return out


def today(requests: dict[str, dict], now: int) -> dict[str, int]:
    return used(requests, _taipei_day(commitments.iso(now)))


def _same_state(state: dict, other: dict | None) -> bool:
    """Generated cells do not reset the external request budget or its restart."""
    return bool(other and all(state[k] == other[k] for k in PARTS))


def _blocked(plan: dict | None, state: dict, now: int) -> bool:
    return bool(
        plan
        and plan.get("blocked")
        and _same_state(state, plan["end_state"])
        and not _come(plan, now)
    )


def _restart(plan: dict | None, now: int) -> bool:
    """The time a blocker named has come: what it waits for is looked at first."""
    return bool(plan and plan.get("blocked") and _come(plan, now))


def _screen(r: dict) -> bool:
    return r.get("event", "").startswith("screen:")


def refill(requests: dict, state: dict, now: int, held: bool) -> tuple[str, str] | None:
    """One pass per mechanism, independent of literature limits and monthly waits."""
    if (
        held
        or len(state["research"]) >= slots.RESEARCH_LIMIT
        or len(state["candidates"]) >= 2
        or open_request(requests, now)
        or any(r["kind"] == "sending" for r in requests.values())
        or (
            _come(planned(requests, now), now)
            and due(requests, state, now, held)[0] == "ask"
        )
    ):
        return None
    status = "有研究單在途" if state["research"] else "研究等待中"
    for cell, topic in state.get("cells", {}).items():
        event = f"screen:{cell}"
        prior = [
            r
            for r in requests.values()
            if r.get("event", "").split(":")[:2] == ["screen", cell]
        ]
        if any(r["kind"] == "result" for r in prior) or len(prior) >= 2:
            continue
        if prior:
            event += ":retry"
        return event, (
            f"候選 {len(state['candidates'])}/2，初篩{'逾時補位' if prior else '預補'}：{topic}。"
            f"{COMMAND} claim --event {event} --owner <對話ID> --note '{cell}'。"
            f"只盤點名單、查重；有差異才提報，無題寫缺口。{status}。"
        )
    if "cells" in state:
        return (
            "exhausted",
            "初篩格子已用完，缺可區別的新資料類別或同持期底名單，請統籌補充來源與反例。",
        )
    return None


def exploration(
    requests: dict, state: dict, now: int, held: bool
) -> tuple[str, str] | None:
    """Offer local screens first, then exploration when sending is unavailable."""
    if (local := refill(requests, state, now, held)) and local[0] != "exhausted":
        return local
    if held or len(state["research"]) >= slots.RESEARCH_LIMIT:
        return None
    kind, _ = due(requests, state, now, held)
    if kind not in ("asked", "limit"):
        return None
    use = today(requests, now)
    if use["classes"] >= CLASSES or use["unsaid"]:
        return None
    last = last_round(requests)
    plan = planned(requests, now)
    # A concrete handoff within the acceptance window already has a timer.
    if (
        plan
        and not plan.get("blocked")
        and now < commitments._epoch(plan["next"]["at"]) <= now + ACCEPT
    ):
        return None
    anchor = last["request_id"] if last else "empty"
    day = _taipei_day(commitments.iso(now))
    event = f"explore:{anchor}:{day}"
    if any(r.get("event") == event for r in requests.values()):
        return None
    context = _plan(plan["next"]) if plan else ""
    return event, (
        f"統籌接手找題探索，{_spent(use) or '未達通知上限'}，今天還能實查 {CLASSES - use['classes']} 類。"
        f"{COMMAND} claim --event {event} --owner <對話ID> --note <方向>。"
        "領取成功才從未覆蓋績效缺口、最新資料與文獻線索找不同機制，查重後先裁決再實查。"
        "無可行題記 --blocked、重啟事件、負責人與時間。" + context
    )


def due(
    requests: dict[str, dict], state: dict, now: int, held: bool | None = None
) -> tuple[str, dict | None]:
    """What to do about STATE: "candidates", "searching", "waiting" (sent, not accepted
    yet), "late" (not for ACCEPT), "asked" (today), "daily" (nothing), "limit" (nothing
    today), "blocked" (no evidence before the restart), "again" (the request returned was not seen to arrive: its own id and text once
    more) or "ask". One known not to have arrived is sent again only while the text would be
    the same. HELD: the daily window, asked of in_daily when not given."""
    if state["candidates"] and not _screen(open_request(requests, now) or {}):
        return "candidates", None
    open_ = open_request(requests, now)
    if open_ and open_["kind"] == "sent":
        late = close_notify._age(open_["at"], now) >= ACCEPT
        return "late" if late else "waiting", open_
    if open_:
        return "searching", open_
    every = list(requests.values())
    unknown = [r for r in every if r["kind"] == "sending"]
    day = _taipei_day(commitments.iso(now))
    use = used(requests, day)
    plan = planned(requests, now)
    if not unknown and _blocked(plan, state, now):
        return "blocked", plan
    full = use["sent"] >= LIMIT or use["classes"] >= CLASSES
    if not (unknown or _come(plan, now)) and any(
        r["kind"] == "result"
        and _taipei_day(r["ended"]) == day
        and not _screen(r)
        and (_same_state(state, r["state"]) or _same_state(state, r.get("end_state")))
        for r in every
    ):
        # Said although nothing is due (#1969 AC-2), but not in the daily window.
        if full and not (in_daily(now) if held is None else held):
            return "limit", None
        return "asked", None
    if in_daily(now) if held is None else held:
        return "daily", None
    if unknown:
        return "again", unknown[-1]
    if full:
        return "limit", None
    failed = [
        r for r in every if r["kind"] == "failed" and _same_state(state, r["state"])
    ]
    if (
        failed
        and failed[-1]["body"]
        == compose(state, requests, now, failed[-1]["request_id"])["body"]
    ):
        return "again", failed[-1]
    return "ask", None


def name() -> str | None:
    to = workflow_config.require()["close_notify_to"]
    return to.removeprefix("bot:") if to else None


def _spent(use: dict[str, int]) -> str:
    """The day's limits that are reached."""
    parts = []
    if use["sent"] >= LIMIT:
        parts.append(f"今天已請 {LIMIT} 次")
    if use["classes"] >= CLASSES:
        parts.append(f"今天已實查 {use['classes']} 類")
    return "、".join(parts)


def _unsaid(use: dict[str, int]) -> str:
    return f"今天有 {use['unsaid']} 輪沒有記實查幾類" if use["unsaid"] else ""


def _plan(batch: dict) -> str:
    at = commitments.taipei(batch["at"])[5:]
    return f"下一批：{batch['data'][:60]}，{batch['owner'][:30]} {at} 接手"


def said(
    requests: dict[str, dict], kind: str, request: dict | None, now: int
) -> str | None:
    """The line for what due() told, or None when there is nothing to say."""
    who, command = name(), f"{COMMAND} send"
    use = today(requests, now)
    if kind == "searching":
        if _screen(request):
            return f"初篩找題中：{request['owner']}，用 {COMMAND} result --request-id {request['request_id']} --none --text <原因> --data <資料> --gap <缺口> --searched-none --no-next <理由>"
        at = commitments.taipei(request.get("accepted", request["at"]))[5:]
        how = f"{who} 已接手" if "body" in request else "已記下有人在找"
        if "event" in request:
            return (
                f"找題中：{request['owner'][:64]} {request['note'][:60]}（{at}），裁決後跑 {COMMAND} result "
                f"--request-id {request['request_id']}，有餘額和新方向用 --next-at now"
            )
        return f"找題中：{how}（{at}），還沒記結果；裁決完、決定都留好了再跑 {ENDED}"
    if kind in ("waiting", "late"):
        at = commitments.taipei(request["at"])[5:]
        accept = ACCEPT_HINT
        if kind == "waiting":
            return f"找題等接手：已請 {who}（{at}），還沒回接手；{accept}"
        return (
            f"找題沒有人接：已請 {who}（{at}），滿 {ACCEPT // 3600} 小時沒回接手；{accept}，"
            f"由統籌補位就跑 {COMMAND} taken --note <在找什麼>"
        )
    if kind == "blocked":
        return f"找題阻塞：{request['blocked']}，{_plan(request['next'])}，缺口：{request['next']['gap']}。其他方向可用 taken --note <方向> --data <資料> --gap <缺口>"
    if kind == "limit":
        return f"找題：#{LIST_ISSUE} 沒有「候選」，{_spent(use)}，隔天再算"
    if kind == "ask":
        plan = planned(requests, now)
        if _restart(plan, now):
            return (
                f"找題阻塞到期：{plan['blocked'][:80]}（{_plan(plan['next'])}，"
                f"缺口：{plan['next']['gap'][:40]}）。先跑 {COMMAND} taken --owner <對話ID> "
                "--note <核對什麼>，核對事件是否發生；沒發生就用 result --none --blocked "
                "--searched-none 把同一批順延，發生了才查重提案"
            )
        notes = [
            f"#{LIST_ISSUE} 沒有「候選」",
            plan and _plan(plan["next"]),
            _unsaid(use),
        ]
        return f"要請 {who} 找題（{'；'.join(filter(None, notes))}）：{command}"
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


def _seen(logs: str, state: dict | None, at: str) -> dict | None:
    """What is kept as "seen" for STATE read AT: "since" stays while the list has had
    candidates, or none, and the same research Issues. Not read (STATE None) changes
    nothing."""
    try:
        with open(os.path.join(logs, STATE), encoding="utf-8") as handle:
            doc = json.load(handle)
    except (OSError, ValueError):
        doc = None
    old, before = get(doc, "seen"), get(doc, "state")
    if not isinstance(old, dict) and isinstance(before, dict):  # from before #1991
        old = {
            "candidates": bool(before.get("candidates")),
            "research": before.get("research"),
            "since": get(doc, "at"),
        }
    if state is None:
        return old
    new = {"candidates": bool(state["candidates"]), "research": state["research"]}
    if "cells" in state:
        new["full"] = len(state["candidates"]) >= 2
    same = isinstance(old, dict) and all(old.get(k) == v for k, v in new.items())
    return {**new, "since": (same and old.get("since")) or at}


def remember(logs: str, now: int, state: dict | None, unread: str = "") -> None:
    """Keep what GitHub said for the monitor (wake). Not kept: said, and the command goes
    on, as the monitor only wakes the coordinator for what patrol.sh lists anyway."""
    doc = {"at": commitments.iso(now), "state": state, "unread": unread or None}
    doc["seen"] = _seen(logs, state, doc["at"])
    try:
        slots._write_json(logs, STATE, doc)
    except OSError as error:
        print(f"{STATE} 寫不進去，monitor 用的是舊的：{error}", file=sys.stderr)


def _unreadable(bad: list[int]) -> str:
    return f"第 {'、'.join(map(str, bad))} 列讀不懂"


def patrol(logs: str, now: int, answer: str) -> list[str]:
    if not name():
        return []
    try:
        state = list_state(slots._json(answer))
    except Unread as error:
        remember(logs, now, None, str(error))
        state, why = None, str(error)
    else:
        remember(logs, now, state)
    requests, bad = read(logs)
    if bad:
        path = os.path.join(logs, FILE)
        return [f"找題請求：判定不了（{path} {_unreadable(bad)}，修好前不送）"]
    if state is None:
        return [f"找題請求：判定不了（{why}）"]
    local = exploration(requests, state, now, in_daily(now))
    if local:
        empty = refill(requests, state, now, in_daily(now))
        return [local[1]] + ([empty[1]] if empty and empty[0] == "exhausted" else [])
    line = said(requests, *due(requests, state, now), now)
    empty = refill(requests, state, now, in_daily(now))
    return ([line] if line else []) + ([empty[1]] if empty else [])


def wake(logs: str, now: int, held: bool) -> tuple[list[tuple[str, str]], str]:
    """What the monitor wakes the coordinator for, (key, summary), one at most; and why it
    cannot be told ("" when it can). The keys: next:<request_id of the round that named the
    batch>, its time came today and nobody took it up; day:<Taipei day>, a request can be
    made again, the last thing here being of an earlier day; accept:<request_id>, sent and
    not accepted for ACCEPT; check:<request_id>, a claim with no result for ACCEPT.
    explore / unclaimed: local discovery or a missed handoff. empty:<Taipei day>:<since>:
    <request_id of the last round>:<research Issues>, the list has no candidate; once while
    it stays so with the same Issues ("seen" in STATE), whatever is decided meanwhile, and
    again after a round has ended (#1991).
    LIMIT does not hold back accept and check (it would be silent for the
    second request of the day): the coordinator takes up what was asked, and taken is no
    request. HELD: the daily window."""
    if not name():
        return [], ""
    requests, bad = read(logs)
    if bad:
        return [], f"{FILE} {_unreadable(bad)}"
    try:
        with open(os.path.join(logs, STATE), encoding="utf-8") as handle:
            doc = json.load(handle)
    except FileNotFoundError:
        return [], ""  # no patrol.sh since #1969
    except ValueError:
        return [], f"{STATE} 讀不懂"
    state = get(doc, "state")
    if state is None and get(doc, "unread"):
        return [], ""  # GitHub not read, which patrol.sh said
    if (
        not isinstance(state, dict)
        or not PARTS <= set(state)
        or not isinstance(state["candidates"], list)
        or not isinstance(state.get("cells", {}), dict)
        or not isinstance(state["research"], list)
    ):
        return [], f"{STATE} 讀不懂"
    local = exploration(requests, state, now, held)
    if local:
        key, line = local
        last = last_round(requests)
        if key.startswith("explore:") and "cells" in state:
            day = _taipei_day(commitments.iso(now))
            return [
                (
                    f"exhausted:{day}",
                    "初篩格子已用完，缺新資料類別或同持期底名單。" + line,
                )
            ], ""
        if key.startswith("screen:"):
            since = get(doc, "seen.since")
            epoch = f"{_taipei_day(commitments.iso(now))}:{since}"
            if since and commitments._valid_iso(since):
                stamps = [
                    since,
                    *(r["ended"] for r in requests.values() if r["kind"] == "result"),
                ]
                if key.endswith(":retry"):
                    stamps.extend(
                        commitments.iso(commitments._epoch(r["at"]) + ACCEPT)
                        for r in requests.values()
                        if r.get("event") == key.removesuffix(":retry")
                    )
                if close_notify._age(max(stamps), now) >= ACCEPT:
                    return [
                        (f"unclaimed:{key}:{epoch}", "仍無人領，現任統籌補位。" + line)
                    ], ""
            return [(f"{key}:{epoch}", line)], ""
        if (
            last
            and not _come(planned(requests, now), now)
            and close_notify._age(last["ended"], now) >= ACCEPT
        ):
            return [(f"unclaimed:{key}", "仍無人領，現任統籌立即補位。" + line)], ""
        return [local], ""
    kind, request = due(requests, state, now, held)
    line = said(requests, kind, request, now)
    if (
        kind == "searching"
        and "event" in request
        and not held
        and _held_for(request, now) >= ACCEPT
    ):
        return [
            (
                f"check:{request['request_id']}",
                f"領取滿兩小時，確認是否中斷，確認失敗才由統籌補位。{line}",
            )
        ], ""
    if kind == "late":
        if held or today(requests, now)["classes"] >= CLASSES:
            return [], ""
        return [(f"accept:{request['request_id']}", line)], ""
    empty = refill(requests, state, now, held)
    if empty and empty[0] == "exhausted":
        return [(f"exhausted:{_taipei_day(commitments.iso(now))}", empty[1])], ""
    if kind != "ask" and not (kind == "again" and request["kind"] == "failed"):
        return [], ""
    day, plan = _taipei_day(commitments.iso(now)), planned(requests, now)
    if _come(plan, now) and _taipei_day(plan["next"]["at"]) == day:
        return [(f"next:{plan['request_id']}", f"接手時間到了沒人接，{line}")], ""
    stamps = [
        r[n]
        for r in requests.values()
        if r["kind"] != "dropped"
        for n in ("at", "accepted", "ended")
        if n in r
    ]
    if stamps and _taipei_day(max(stamps)) < day:
        prefix = "" if _restart(plan, now) else "隔天可以再請，"
        return [(f"day:{day}", prefix + line)], ""
    if len(state["research"]) < slots.RESEARCH_LIMIT:
        research = "-".join(map(str, state["research"]))
        since = get(doc, "seen.since") or get(doc, "at")
        ended = (last_round(requests) or {}).get("request_id", "")
        return [(f"empty:{day}:{since}:{ended}:{research}", line)], ""
    return [], ""


# --- the commands -----------------------------------------------------------------------


def live_state(logs: str) -> dict:
    """The state on GitHub now: patrol.sh's own query, one call. Kept for the monitor."""
    owner, _, repo = workflow_config.repo().partition("/")
    args = ["api", "graphql", "-f", f"owner={owner}", "-f", f"name={repo}"]
    try:
        # A partial answer comes with exit 1; list_state wants whole what it reads of it.
        answer, why = close_notify.call(
            "gh", [*args, "-f", f"query={slots.QUERY}"], close_notify.SEND_TIMEOUT
        )
    except close_notify.NotStarted as error:
        answer, why = None, str(error)
    now = close_notify._now()
    try:
        state = list_state(answer)
    except Unread as error:
        remember(logs, now, None, str(error))
        raise Refused(
            1, f"判定不了，沒有送也沒有記：{error}{why and f'；{why}'}"
        ) from None
    remember(logs, now, state)
    return state


def _named(requests: dict[str, dict], now: int) -> str:
    """The batch the request names, or why it names none."""
    plan = planned(requests, now)
    if plan is None:
        reason = (last_round(requests) or {}).get("no_next")
        return (
            f"指定的下一批：沒有{f'（上一輪寫的理由：{reason}）' if reason else ''}\n"
        )
    batch = plan["next"]
    basis = f"- 新依據：{batch['basis']}\n" if batch.get("basis") else ""
    return (
        "指定的下一批：\n"
        f"- 資料：{batch['data']}\n"
        f"- 缺口：{batch['gap']}\n"
        f"- 負責人：{batch['owner']}\n"
        f"- 接手時間：{commitments.taipei(batch['at'])}（台北）\n{basis}"
    )


def compose(
    state: dict, requests: dict[str, dict], now: int, request_id: str
) -> dict[str, str]:
    use = today(requests, now)
    unsaid = _unsaid(use)
    left = f"今天還能實查 {max(0, CLASSES - use['classes'])} 類，這一輪最多 {ROUND} 類"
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
            f"#{LIST_ISSUE} 最新的決定：{decision}\n"
            f"{left}{f'（{unsaid}，要先扣掉）' if unsaid else ''}\n\n"
            f"{_named(requests, now)}\n"
            f"請在管理 checkout 跑 {COMMAND} claim --event request:{request_id} --owner <對話ID> --note <方向>，"
            "只有 exit 0 且印出領取成功的對話能接手，其餘立即停止。"
            f"領取後請明確回「接手」並附對話 ID 和本輪編號；{ACCEPT // 3600} 小時內沒回，由統籌補位。\n"
            "從未覆蓋績效缺口與新證據找不同機制，先探索，不直接登記。"
            "先回題目並確認無人重複，等統籌裁決才查文獻。初篩按角色查重、整批凍結；正式登記標準照舊，"
            "派工只由統籌做。\n"
            "找完請回一則：合格的題目；沒有的話，列試過的題目、不開的原因與重開條件。"
            "同一則寫明實際搜過、篩讀過的類別（跨夜的寫哪一天查的），以及下一批的資料、"
            "缺口、負責人、接手時間；重提查過的同一組要附新依據。\n"
        ),
    }


def send(log: tuple[str, str]) -> int:
    to = workflow_config.require()["close_notify_to"]
    state = live_state(log[0])
    now = close_notify._now()
    with commitments.locked(log[0], FILE):
        requests = usable(log[0])
        kind, request = due(requests, state, now)
        if kind in ("limit", "daily"):
            why = said(requests, kind, None, now) or "daily 時段不請，過後再跑"
            raise Refused(1, f"沒有送：{why}")
        if kind == "candidates":
            rows = "、".join(map(str, state["candidates"]))
            print(f"不用送：#{LIST_ISSUE} 還有候選（第 {rows} 項）")
            return 0
        if kind in ("searching", "waiting", "late", "asked", "blocked"):
            use = today(requests, now)
            count = _unsaid(use) or f"今天已實查 {use['classes']} 類"
            why = said(requests, kind, request, now) or (
                f"這個狀態今天已經請過，也有結果了（{count}）；隔天可以再請"
            )
            print(f"沒有再送：{why}")
            return 0
        tried, failed = kind == "again", False
        if tried:
            _refuse_busy(request, now)
            failed = request["kind"] == "failed"
        else:
            request = {"request_id": str(uuid.uuid4()), "to": to, "state": state}
            request.update(compose(state, requests, now, request["request_id"]))
            request.update(_carried(planned(requests, now)))
        record_sending(log, request)

    def again() -> None:
        with commitments.locked(log[0], FILE):
            record_sending(log, request)

    outcome, message, why = close_notify.deliver(request, tried, failed, again)
    return settle(log, request, outcome, message, why)


def _carried(plan: dict | None) -> dict:
    return {"batch": plan["next"]} if plan else {}


def _refuse_busy(request: dict, now: int) -> None:
    if request["kind"] == "sending" and close_notify._age(request["at"], now) < BUSY:
        raise Refused(
            4,
            f"{BUSY} 秒內才送過、還沒有結果，可能有另一個程序正在送；過了再跑同一個命令，"
            "會先查有沒有送到",
        )


def record_sending(log: tuple[str, str], request: dict) -> None:
    names = ("state", "to", "subject", "body", "batch")
    fields = {n: request[n] for n in names if n in request}
    write(log, "sending", request["request_id"], **fields)


def settle(log, request: dict, outcome: str, message: str | None, why: str) -> int:
    """Write down what Orca has of REQUEST, and say it."""
    request_id = request["request_id"]
    if outcome == "completed":
        with commitments.locked(log[0], FILE):
            write(log, "sent", request_id, message_id=message)
        print(f"找題請求已送到 {request['to']}：{message or NO_ID}；{ACCEPT_HINT}")
        return 0
    if outcome == "absent":
        with commitments.locked(log[0], FILE):
            write(log, "failed", request_id, reason=why)
        print(f"找題請求沒有送到（{why}）；補送：{COMMAND} send", file=sys.stderr)
        return 1
    print(
        f"找題請求結果不明（{why or 'Orca 還沒記下結果'}）：request {request_id}。"
        f"{BUSY} 秒後再跑 {COMMAND} send；一直查不出來就問對方：{ACCEPT_HINT}；沒收到就跑 {COMMAND} drop --reason <理由>",
        file=sys.stderr,
    )
    return 4


def _said(text: str, option: str) -> str:
    text = commitments.one_line(text)
    if not text:
        raise Refused(64, f"{option} 不能是空的")
    return text


def _event_key(event: str) -> bool:
    """One canonical source timestamp per trigger, never the time of receipt."""
    if event.startswith("screen:"):
        return bool(re.fullmatch(r"screen:[a-f0-9]{16}(:retry)?", event))
    if event.startswith("explore:"):
        return bool(re.fullmatch(r"explore:[a-z0-9-]+:[0-9-]+", event))
    if event.startswith("issue:"):
        closed = close_notify.KEY_RE.fullmatch(event.removeprefix("issue:"))
        return bool(closed and commitments._valid_iso(closed[2]))
    if event.startswith("item:"):
        item, _, stamp = event.partition("@")
        try:
            local = datetime.fromisoformat(stamp)
        except ValueError:
            return False
        return bool(
            re.fullmatch(r"item:[1-9][0-9]*", item)
            and local.tzinfo is None
            and local.isoformat(timespec="minutes") == stamp
        )
    return bool(re.fullmatch(r"request:[a-z0-9-]+", event))


def _copied(batch: dict) -> str:
    """The options of result that name BATCH again, to be pasted."""
    at = datetime.fromtimestamp(commitments._epoch(batch["at"]), commitments.TAIPEI)
    given = {**batch, "at": at.isoformat()}
    names = [n for n in (*BATCH, "basis") if given.get(n)]
    return " ".join(f"--next-{n} {shlex.quote(given[n])}" for n in names)


def _say_carried(batch: dict) -> None:
    print(f"接的是上一輪指定的{_plan(batch)}")
    print(f"記結果要放回或順延這一批就照抄（順延只改 --next-at）：{_copied(batch)}")


def _unused_direction(data, gap):
    if data is not None or gap is not None:
        print("本次未另領阻塞以外的方向，未採用 --data、--gap。")


def separate(plan, state, now, data, gap):
    if not _blocked(plan, state, now):
        _unused_direction(data, gap)
        return {}
    if (
        not data
        or not gap
        or all(
            _key(plan["next"][k]) == _key(v) for k, v in (("data", data), ("gap", gap))
        )
    ):
        raise Refused(3, "原題尚未到重啟時間，其他方向請帶 --data 與 --gap")
    return {"separate": {"data": _said(data, "--data"), "gap": _said(gap, "--gap")}}


def acquire(log, event: str, owner: str, note: str, data=None, gap=None) -> int:
    """Grant work once across chats, including duplicate deliveries after closure."""
    owner = _said(owner, "--owner")
    if not _event_key(event):
        raise Refused(
            64,
            "--event 請沿用巡查列的 screen 或 explore 鍵或用 request:<請求 UUID>、item:<編號>@YYYY-MM-DDTHH:MM（台北）或 issue:<單號>@<通知的 UTC 關單時間>",
        )
    event, note = _said(event, "--event"), _said(note, "--note")
    state, later = live_state(log[0]), None
    with commitments.locked(log[0], FILE):
        requests = usable(log[0])
        now = close_notify._now()
        if in_daily(now):
            raise Refused(1, "daily 時段不領取，放行後再試")
        left = CLASSES - today(requests, now)["classes"]
        local_only = event.startswith("screen:")
        if local_only:
            offer = refill(requests, state, now, False)
            if not offer or offer[0] != event:
                raise Refused(3, "初篩已領取或失效，請重新巡查")
            left = 0
        if not local_only and left <= 0:
            raise Refused(1, f"今天已實查 {CLASSES - left} 類，台北隔日再查")
        if not local_only and state["candidates"]:
            raise Refused(1, "已有候選，請先開單")
        if any(r.get("event") == event for r in requests.values()):
            raise Refused(3, "這個事件已領取，不要再查")
        active = open_request(requests, now)
        pending = [r for r in requests.values() if r["kind"] == "sending"]
        if event.startswith("request:"):
            rid = event.split(":", 1)[1]
            target = active or (pending[-1] if pending else None)
            if (
                not target
                or target["request_id"] != rid
                or target["kind"] not in ("sent", "sending")
            ):
                raise Refused(3, "請求已結束、有人接手或編號不符")
            _unused_direction(data, gap)
            carried = {"batch": target["batch"]} if "batch" in target else {}
            write(log, "accepted", rid, event=event, owner=owner, note=note)
        else:
            if active or pending:
                raise Refused(3, "有人在找或送達待確認，不要再查")
            rid = str(uuid.uuid4())
            plan = None if local_only else planned(requests, now)
            other = separate(plan, state, now, data, gap)
            if event.startswith("explore:"):
                local = exploration(requests, state, now, False)
                if not local or local[0] != event:
                    raise Refused(3, "探索已失效，請重新巡查")
                if not _come(plan, now):
                    later, plan = plan, None
            carried = other or _carried(plan)
            write(
                log,
                "taken",
                rid,
                state=state,
                event=event,
                owner=owner,
                note=note,
                **carried,
            )
    print(f"領取成功 --request-id {rid}，本輪最多實查 {min(left, ROUND)} 類")
    if later:
        print(f"原定的下一批還沒到期，記結果時照抄：{_copied(later['next'])}")
    if "batch" in carried:
        _say_carried(carried["batch"])
    return 0


def taken(
    log: tuple[str, str], note: str, owner: str | None = None, data=None, gap=None
) -> int:
    """Somebody is searching. With a request sent and not accepted for ACCEPT, this is the
    coordinator in the other's place."""
    note, state = _said(note, "--note"), live_state(log[0])
    now = close_notify._now()
    with commitments.locked(log[0], FILE):
        requests = usable(log[0])
        other = separate(planned(requests, now), state, now, data, gap)
        if other and in_daily(now):
            raise Refused(1, "daily 時段不領取")
        open_ = open_request(requests, now)
        late = open_ and open_["kind"] == "sent"
        late = late and close_notify._age(open_["at"], now) >= ACCEPT
        if open_ and not late:
            kind = "waiting" if open_["kind"] == "sent" else "searching"
            raise Refused(3, f"沒有再記：{said(requests, kind, open_, now)}")
        if any(r["kind"] == "sending" for r in requests.values()):
            # A second record would leave that request to be sent again once this one ends.
            raise Refused(
                4,
                f"沒有記：上次的請求結果不明。{ACCEPT_HINT}；"
                f"沒收到就先跑 {COMMAND} drop --reason <理由>，再記一次",
            )
        use = today(requests, now)
        if use["classes"] >= CLASSES:
            raise Refused(1, f"沒有記：今天已實查 {use['classes']} 類，隔天再算")
        carried = other or _carried(planned(requests, now))
        if late and "batch" in open_:
            carried = {"batch": open_["batch"]}
        rid = str(uuid.uuid4())
        if owner is not None:
            carried.update(event=f"taken:{rid}", owner=_said(owner, "--owner"))
        write(log, "taken", rid, state=state, note=note, **carried)
    print(f"已記下有人在找題：{note[:60]} --request-id {rid}")
    if "batch" in carried:
        _say_carried(carried["batch"])
    return 0


def accept(log: tuple[str, str], note: str) -> int:
    """The other side takes the newest request up. Also one whose outcome is not known:
    they have it. Too late once the coordinator took it up (taken): two would look up the
    same batch (#1969 8180890127)."""
    note, now = commitments.one_line(note), close_notify._now()
    with commitments.locked(log[0], FILE):
        made = [r for r in usable(log[0]).values() if r["kind"] not in _NEVER]
        request = made[-1] if made else {"kind": None}
        if request["kind"] == "accepted":
            raise Refused(3, "已經記過接手，沒有再記")
        if request["kind"] == "taken" and _held_for(request, now) < SEARCH:
            at = commitments.taipei(request["at"])[5:]
            raise Refused(
                3,
                f"沒有記接手：現在已經有人在找（{at} 記的：{request['note']}）。告訴對方這一批"
                "有人查了，不要再查",
            )
        if request["kind"] not in ("sent", "sending"):
            raise Refused(3, "沒有等接手的找題請求；對方自己要找就用 taken --note")
        write(log, "accepted", request["request_id"], note=note)
    print(f"已記下 {name()} 接手（{commitments.taipei(request['at'])} 送的那一次）")
    return 0


def _unended(requests: dict[str, dict], now: int) -> dict:
    """The request a result is of: the newest of the last SEARCH seconds, else the newest."""
    left = [r for r in _not_over(requests) if r["kind"] in _UNENDED]
    if not left:
        raise Refused(3, "沒有還沒記結果的找題請求")
    fresh = [r for r in left if _held_for(r, now) < SEARCH]
    return (fresh or left)[0]


def _key(text: str) -> str:
    return "".join(unicodedata.normalize("NFKC", text).split()).casefold()


def _things(data: str) -> set[str]:
    return {_key(x) for x in re.split(r"[、，,;；]", data)} - {""}


def _searched(args) -> list[str]:
    """The classes the round looked up, from the arguments."""
    if args.searched_none == bool(args.searched):
        raise Refused(
            64,
            "沒有寫入：實際搜過、篩讀過的每一類寫一個 --searched <類別>（最多 "
            f"{ROUND} 個），沒有實查寫 --searched-none，兩種選一種",
        )
    classes = {}
    for text in args.searched or []:
        if len(_things(text)) != 1:
            raise Refused(64, f"沒有寫入：一個 --searched 寫一類，不能空白：{text!r}")
        classes.setdefault(_key(text), commitments.one_line(text))
    if len(classes) > ROUND:
        raise Refused(
            64, f"沒有寫入：一輪最多實查 {ROUND} 類，這裡有 {len(classes)} 類"
        )
    if args.searched_on is not None and not (classes and _day(args.searched_on)):
        raise Refused(
            64, "沒有寫入：--searched-on 要是 YYYY-MM-DD，和 --searched 一起用"
        )
    return list(classes.values())


def _next(args, now: int) -> dict:
    """{"next": the batch} or {"no_next": the reason}, from the arguments."""
    given = {
        "data": args.next_data,
        "gap": args.next_gap,
        "owner": args.next_owner,
        "at": args.next_at,
    }
    if args.no_next is not None:
        if any(v is not None for v in (*given.values(), args.next_basis)):
            raise Refused(64, "沒有寫入：--no-next 不能和 --next-… 一起用")
        return {"no_next": _said(args.no_next, "沒有寫入：--no-next")}
    batch = {k: commitments.one_line(v or "") for k, v in given.items()}
    missing = [f"--next-{k}" for k, v in batch.items() if not v]
    if missing or not _things(batch["data"]):
        raise Refused(
            64,
            f"沒有寫入：下一批缺 {'、'.join(missing or ['--next-data'])}；真的沒有下一批就寫 "
            "--no-next <理由，含重開條件與最早日期>",
        )
    immediate = batch["at"] == "now"
    try:
        batch["at"] = (
            commitments.iso(now) if immediate else commitments.parse_due(batch["at"])
        )
    except ValueError:
        raise Refused(64, "沒有寫入：--next-at 要寫成 2026-12-30T13:00+08:00") from None
    if not immediate and commitments._epoch(batch["at"]) <= now:
        raise Refused(64, "沒有寫入：--next-at 已經過了")
    if commitments._epoch(batch["at"]) > now + AHEAD:
        raise Refused(64, f"沒有寫入：--next-at 不能超過 {AHEAD // 86400} 天以後")
    if args.next_basis is not None:
        batch["basis"] = _said(args.next_basis, "沒有寫入：--next-basis")
    return {"next": batch}


def _refuse_repeat(rounds: list[dict], batch: dict) -> None:
    """BATCH against ROUNDS, the ones that ended: data all looked at before for the same gap
    needs a basis, and not one such a round had already."""
    same = [r for r in rounds if "gap" in r and _key(r["gap"]) == _key(batch["gap"])]
    seen = set()
    for r in same:
        seen |= _things(r["data"]).union(*map(_things, r.get("searched", [])))
    if not _things(batch["data"]) <= seen:
        return
    had = {_key(r.get("batch", {}).get("basis", "")) for r in same} - {""}
    if "basis" not in batch or _key(batch["basis"]) in had:
        raise Refused(
            64,
            "沒有寫入：這一組資料與缺口以前查過。有新依據（資料版本、缺口的新量測或文獻"
            "連結，不能是用過的那一個）就加 --next-basis；沒有就換一組，或改寫 --no-next "
            "<重開條件與最早日期>",
        )


def result(log: tuple[str, str], args) -> int:
    text = _said(args.text, "--text")
    now, outcome = close_notify._now(), args.outcome
    fields = {"searched": _searched(args), **_next(args, now)}
    if (args.data is None) != (args.gap is None):
        raise Refused(64, "沒有寫入：--data 與 --gap 要一起寫")
    about = {}
    if args.data is not None:
        about = {"data": _said(args.data, "--data"), "gap": _said(args.gap, "--gap")}
    immediate = args.next_at == "now"
    if args.blocked is not None:
        if outcome != "none" or immediate or "next" not in fields:
            raise Refused(
                64,
                "--blocked 要用 --none 並寫明下一批重啟事件、缺口、負責人與未來時間；"
                + PROPOSED,
            )
        fields["blocked"] = _said(args.blocked, "--blocked")
    if outcome == "none" or immediate:
        state = live_state(log[0])
        if outcome == "none":
            fields["end_state"] = state
    with commitments.locked(log[0], FILE):
        requests = usable(log[0])
        request = _unended(requests, now)
        if (
            args.request_id or "event" in request or immediate
        ) and args.request_id != request["request_id"]:
            raise Refused(3, "請用本輪領取的 --request-id，沒有寫入")
        if "event" in request and request != next(
            r for r in reversed(requests.values()) if r["kind"] not in _NEVER
        ):
            raise Refused(3, "已經補位，舊結果不能寫入")
        if request.get("separate") and (
            about != request["separate"] or "next" in fields
        ):
            raise Refused(64, "另領方向請照原資料與缺口回報並用 --no-next，原題保留")
        if _screen(request):
            if _held_for(request, close_notify._now()) >= ACCEPT:
                raise Refused(3, "初篩領取已過期，請重新巡查")
            if fields["searched"] or "next" in fields:
                raise Refused(64, "本機初篩只用 --searched-none 和 --no-next，外搜另領")
        if immediate:
            if in_daily(close_notify._now()):
                raise Refused(1, "daily 時段不能續查，請改填放行後的時間")
            if state["candidates"]:
                raise Refused(1, f"已有候選，請先開單，不立即續查；{PROPOSED}")
            if request.get("owner") != fields["next"]["owner"]:
                raise Refused(3, "立即接續只限原領取對話，請核對 --next-owner")
        if (
            request.get("event", "").startswith("explore:")
            and not immediate
            and not args.blocked
            and outcome != "proposal"
        ):
            raise Refused(
                64,
                "探索無題須用 --blocked 寫明阻塞與重啟安排，有方向請立即續領；"
                + PROPOSED,
            )
        if not about:
            if "batch" not in request:
                raise Refused(
                    64,
                    "沒有寫入：這一輪沒有指定的下一批可以對，用 --data、--gap 寫這一輪查的"
                    "資料與缺口",
                )
            about = {n: request["batch"][n] for n in ("data", "gap")}
        fields.update(about)
        this_day = _taipei_day(commitments.iso(now))
        day = args.searched_on or this_day
        if not _taipei_day(request["at"]) <= day <= this_day:
            raise Refused(
                64, "沒有寫入：--searched-on 要在這一輪開始那天到今天之間（台北）"
            )
        fields["searched_on"] = day
        use = used(requests, day)
        use["classes"] += len(fields["searched"])
        # What waited to be taken up when this round began, and still does.
        others = {k: r for k, r in requests.items() if k != request["request_id"]}
        pending = (planned(others, now) or {}).get("next")
        if "next" in fields:
            ended = [r for r in requests.values() if r["kind"] == "result"]
            # A missed publication can move the same pending check forward without
            # pretending that a new source exists or that a search was performed.
            batch = request.get("batch")
            following = fields["next"]
            postpone = (
                "blocked" in fields
                and not fields["searched"]
                and batch is not None
                and following.get("basis") in (None, batch.get("basis"))
                and commitments._epoch(batch["at"]) <= now
                and commitments._epoch(following["at"])
                > commitments._epoch(batch["at"])
                and all(batch[k] == fields[k] == following[k] for k in ("data", "gap"))
            )
            # Kept as it was; by a round about that batch only when it was looked at too
            # early, which is no search.
            early = "blocked" in fields and not fields["searched"]
            kept = (
                pending is not None
                and all(pending[k] == following[k] for k in ("data", "gap", "at"))
                and (
                    early
                    or any(_key(fields[k]) != _key(pending[k]) for k in ("data", "gap"))
                )
            )
            if kept and "basis" in pending:
                following.setdefault("basis", pending["basis"])
            if not (postpone or kept):
                _refuse_repeat([*ended, {**request, **fields}], following)
            full = today(requests, now)["classes"]
            full += len(fields["searched"]) * (day == this_day)
            if full >= CLASSES and _taipei_day(fields["next"]["at"]) == this_day:
                raise Refused(
                    64, f"沒有寫入：今天已實查 {full} 類，--next-at 要在明天以後"
                )
        ended_record = _record(
            log, "result", request["request_id"], outcome=outcome, text=text, **fields
        )
        if immediate:
            rid = str(uuid.uuid4())
            batch = fields["next"]
            continuation = _record(
                log,
                "taken",
                rid,
                state=state,
                event=f"next:{request['request_id']}",
                owner=batch["owner"],
                note=batch["data"],
                batch=batch,
            )
            # A failed append must leave the original claim open for retry.
            commitments.append(log[0], ended_record, FILE, continuation)
            print(
                f"請回覆 {batch['owner']}：已為你續領 --request-id {rid}，立即查重並提報"
                f"「{batch['data']}」（{batch['gap']}），等統籌裁決才查文獻，本輪最多實查 {min(CLASSES - full, ROUND)} 類。"
            )
        else:
            commitments.append(log[0], ended_record, FILE)
    how = f"送給 {request['to']} " if "to" in request else "記下有人在找"
    print(
        f"已記下結果（{'沒找到' if outcome == 'none' else '有提案'}）：{text}"
        f"（記到 {commitments.taipei(request['at'])} {how}的那一次）"
    )
    unsaid = f"，另有 {use['unsaid']} 輪沒有記" if use["unsaid"] else ""
    print(
        f"實查 {len(fields['searched'])} 類，算在 {day}，那天合計 {use['classes']} 類{unsaid}"
    )
    if use["classes"] > CLASSES:
        print(f"超過每天 {CLASSES} 類的上限，照實記下", file=sys.stderr)
    plan = fields.get("next")
    if "blocked" in fields:
        print(f"找題阻塞：{fields['blocked']}，重啟缺口：{plan['gap']}")
    print(_plan(plan) if plan else f"沒有下一批：{fields['no_next']}")
    left = not plan and pending and "batch" not in request
    if left and commitments._epoch(pending["at"]) > now:
        # A separate direction takes nothing up (planned() passes it over).
        if request.get("separate"):
            print(f"原定的下一批照舊，到時會提醒：{_plan(pending)}")
        else:
            print(
                f"原定的下一批沒有帶下去，不會再提醒：{_plan(pending)}", file=sys.stderr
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
    sub = commands.add_parser("claim", parents=[common])
    sub.add_argument("--event", required=True)
    sub.add_argument("--data")
    sub.add_argument("--gap")
    sub.add_argument("--owner", required=True)
    sub.add_argument("--note", required=True)
    sub = commands.add_parser("accept", parents=[common])
    sub.add_argument("--note", dest="text", default="")
    for command, option in (
        ("taken", "--note"),
        ("result", "--text"),
        ("drop", "--reason"),
    ):
        sub = commands.add_parser(command, parents=[common])
        sub.add_argument(option, dest="text", required=True)
        if command == "taken":
            sub.add_argument("--data")
            sub.add_argument("--gap")
            sub.add_argument("--owner")
        if command == "result":
            sub.add_argument("--request-id")
            sub.add_argument(
                "--blocked", help="具體阻塞，搭配 --none 和重啟事件、缺口、負責人、時間"
            )
            sub.add_argument(
                "--searched",
                action="append",
                metavar="類別",
                help=f"實際搜過、篩讀過的一類；每類寫一次，每輪最多 {ROUND} 類",
            )
            sub.add_argument(
                "--searched-none", action="store_true", help="這一輪沒有實查"
            )
            sub.add_argument(
                "--searched-on",
                metavar="YYYY-MM-DD",
                help="跨夜的一輪實際查的那天（台北），不寫就是今天",
            )
            for option, about in RESULT_HELP.items():
                sub.add_argument(option, help=about)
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
        if not name() and args.command == "claim":
            raise Refused(3, "未設定通知對象，無法領取")
        if not name():
            print("workflow.json 沒有設定 close_notify_to，沒有送也沒有記")
            return 0
        if args.command == "claim":
            return acquire(log, args.event, args.owner, args.note, args.data, args.gap)
        if args.command == "send":
            return send(log)
        if args.command == "accept":
            return accept(log, args.text)
        if args.command == "taken":
            return taken(log, args.text, args.owner, args.data, args.gap)
        if args.command == "result":
            return result(log, args)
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
