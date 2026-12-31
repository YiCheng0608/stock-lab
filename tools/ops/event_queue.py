"""Event queue of the coordinator's event monitor (Issue #316).

monitor.sh polls GitHub (open PRs, new comments) and Orca (task worktrees), and hands
the answers to ``record``, which also asks the project's event sources (workflow.json
event_sources, #1460; see "project event sources" below), turns everything into
events, drops the ones already queued and appends the rest. The coordinator reads the
queue through patrol.sh and marks what it handled with ``done``. Nothing here calls gh,
orca or an LLM: the shell scripts do, so the tests can fake them on PATH.

Files, all in the queue directory LOGS (monitor.sh --queue-dir, default <data>/logs/;
where the monitor runs in a container, the host directory bind mounted there, #338,
docs/ops/MONITOR.md), each with a single writer:

  events.jsonl            monitor.sh; one JSON object per line, appended:
    {"type": "event", "seq", "id", "kind", "detected_at", "at", "ref", "summary", "url"}
        a new event. ``id`` is the dedup key: one PR's CI run (head commit, workflow run
        id, conclusion of its required check), one comment id, one Taipei day of gh
        refused by GitHub (gh_auth:<day>, the monitor's own call or a project source's),
        and whatever a project event source keys its events by. ``seq`` counts up
        from 1. ``at`` is the source's own time (or null).
        A quiet event (#440) has one more field, ``quiet``, the reason it needs nobody:
        ``coordinator_comment`` (the comment ends with comment.sh's mark),
        ``pr_gone``, ``merge_with_ci`` (a CLEAN or UNSTABLE merge state first seen
        in the same poll as a new CI result of the same PR and head), and since #711
        ``monitor_comment`` (the monitor's own 請開統籌 comment on #1), ``echo``
        (回報：開工, 回報：收到…) and ``task_pr_gone`` (engineer_waiting or
        engineer_ended of a branch whose PR has left the open list). A quiet event is
        listed by patrol.sh and marked done like any other, but it is not pending: it
        wakes nobody and does not count for the hour before the #1 comment. Lines
        written before #440 have no ``quiet`` and are read as they were.
        Any other event has ``tier`` (#711), how soon it wakes the coordinator:
        ``urgent`` at once, tried again every poll while the terminal is not idle;
        ``now`` at once, a failed wake tried again after WAKE_RETRY; ``batch`` with
        the next wake, or once the oldest one not notified has waited BATCH_CAP (then
        as ``now``). Lines written before #711 have no ``tier`` and are read as
        ``now``. ``tier_of`` says which events get which.
        An engineer session's event (#595) may have one more field, ``detail``: the
        session's whole last message (500 characters at most), printed by patrol.sh.
    {"type": "wake", "at", "ok", "terminal", "upto", "detail"}
        the coordinator terminal was sent "有 N 個事件…" (ok) or the send failed; a
        successful wake covers every event up to seq ``upto``. ``detail`` of a failed
        one: not_idle, prompt_blocked (the terminal at a permission or trust menu,
        #720), send_failed or no_heartbeat.
    {"type": "stale", "at", "key", "url"}
        the #1 comment asking the user to open a coordinator (key ``heartbeat:…``), or
        to look at the menu the coordinator has been stopped at (``prompt_blocked:…``,
        #720); one per ``key``.
  events-done.jsonl       patrol.sh --done: {"type": "done", "at", "session_id", "ids"}
  monitor-state.json      monitor.sh: comment cursor, last poll, open PR snapshot, the
                          event sources' status lines (jobs, patrol.sh prints them) and
                          since #1460 why a source gave none (source_errors), since
                          #1838 daily_open_until (daily_hold), and since
                          #873 engineer_menus: the engineer terminals at a permission or
                          trust menu, since when (engineer_menu_events; slots.py puts
                          them on the slot lines). One that has been there
                          PROMPT_BLOCKED_AFTER is an engineer_prompt_blocked event (now).
  slots-verdict.json      read only; patrol.sh's last slots verdict (slots.verdict_doc,
                          #1582): slot_reminders makes a slots_reminder event of it,
                          one per Taipei hour while it says 11 or 13, one per Taipei
                          day for a 13 whose no_topic is valid (#1892).
  disk-guard.json         read only; disk_guard.py's last cleanup (#1760): its alert, still
                          below a limit after it, is a disk_low event (disk_events).
  process-health.jsonl    read only; process_health.py's daily checks (#1762): the last
                          line's alert is the day's process_health event (health_events).
  commitments.jsonl       read only; commit.sh's commitments (commitments.py): each one
                          past due and not kept is a commitment_due event, again every
                          24 hours (commitment_events, #1894). Why it, or a line of it,
                          was not read is commitments_problem in monitor-state.json.
  topic-request.jsonl, topic-state.json
                          read only; topic_request.py's: a request for research topics
                          that can be made again, whose batch is due (after a blocker:
                          its event to be checked first), or that nobody accepted, a
                          claim still awaiting a result after two hours, a list with no
                          candidate, or an exploration to claim, or not claimed for two
                          hours, is a topic_due event (#1969, #1981, #1989, #1991). Why
                          they were not read is topics_problem in monitor-state.json.
  sessions/<id>.json      read only; written on the host by the turn hook of engineer
                          sessions (tools/ops/turn_hook.cjs, #595): state working,
                          stopped (with commented, last_message), failed (an API
                          error) or ended. A turn stopped without a comment for more than
                          30 minutes is an engineer_waiting event, a failed turn an
                          engineer_failed one, a session ended while its task worktree is
                          still there an engineer_ended one; all keyed by session and
                          ended_at. A file that fails is skipped alone (session_skipped).
  monitor-heartbeat.json  monitor.sh, every poll: {"written_at", "pid", "mode", "gh_calls",
                          "gh_failed_polls", "gh_failed_since", "gh_error"}: polls in a
                          row with a failed gh call, since when, the last gh error; and
                          since #1509 "runner" and "host" when monitor.sh was given
                          --runner (a host runner, monitor_runner.sh): who polled

A line that cannot be read (a partial last line) is skipped; an append after one
starts on a new line, so only the partial line is lost. Times are UTC ISO
(2026-10-28T01:23:45Z); NOW is epoch seconds.

Subcommands (LOGS is <data>/logs):
  since LOGS NOW                  the comment cursor to poll with
  stale LOGS NOW [--record-only]  "KEY<TAB>BODY" when a #1 comment is due (請開統籌, or
                                  統籌停在確認框, #720), else nothing
  record LOGS NOW [--prs F] [--comments F] [--worktrees F] [--source-logs DIR]
         [--gh-refused ERROR] [--terminals F] [--repo-id ID]
                                  append the new events and print
                                  "new=N pending=P unnotified=U wake=0|1 terminal=H";
                                  ID is this project's Orca repo: another's rows in
                                  the --worktrees listing do not count (own_listing)
  note-wake LOGS NOW OK TERMINAL DETAIL     OK is 1 or 0
  note-stale LOGS NOW KEY URL     URL "-" in record-only mode: kept in the state only
  beat LOGS NOW MODE GH_CALLS PID GH_FAILED [GH_ERROR [RUNNER HOST]]   GH_FAILED is
                                  1 or 0; RUNNER and HOST are left out of the heartbeat
                                  when RUNNER is empty
  pending LOGS                    the events not done yet: pending, then quiet
  status LOGS NOW                 the monitor's heartbeat and its last open PR snapshot
  done LOGS NOW SESSION X...      mark done; X is an event id, or a seq for every event
                                  not done up to it (pending or quiet)
  host-programs                   "PROGRAM<TAB>SOURCE、..." for each program the event
                                  sources need on a host runner's PATH (HOST_PROGRAMS,
                                  #1514); exit 2 with the reason when one cannot be asked

An option record or stale does not know, or one without its value, exits 64 with the
option on stderr before anything is read or written (#1509): a monitor.sh of another
version than this file is a poll_failed line, not a poll that silently drops a source.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from coordinator_json import (
    WORKFLOW,
    _commitments,
    cancelled_run,
    coordinator_comment,
    folder_name,
    latest_checks,
    newest_ci_run,
    on_task_branch,
    one_line,
    own_rows,
    pr_line,
    run_gate,
    run_id,
    task_issue,
    without_mark,
)

try:
    import daily_gate
except Exception:  # then the whole daily window is closed (daily_hold)
    daily_gate = None

EVENTS = "events.jsonl"
DONE = "events-done.jsonl"
STATE = "monitor-state.json"
BEAT = "monitor-heartbeat.json"
COORDINATOR_HEARTBEAT = "coordinator-heartbeat.json"

# The first poll looks this far back; later polls start from the cursor.
FIRST_LOOK_BACK = 3600
# GitHub's since= is on updated_at; the overlap catches a comment indexed late.
CURSOR_OVERLAP = 60
# A failed wake is tried again after this long, not on every poll.
WAKE_RETRY = 600
# No coordinator heartbeat since an event arrived this long ago: ask the user on #1
# (the handbook's 60-minute liveness window; the monitor never opens a session).
STALE_AFTER = 3600
# A coordinator terminal at a permission or trust menu (the waker's exit 4, #720): its
# wakes are recorded with this detail. Once they span this long and number this many,
# the #1 comment asks the user to look at the menu (decided on #720, 6883373444).
PROMPT_BLOCKED = "prompt_blocked"
PROMPT_BLOCKED_AFTER = 600
PROMPT_BLOCKED_WAKES = 2
# An engineer terminal at such a menu that long (the same PROMPT_BLOCKED_AFTER) is an
# event of this kind (#873, engineer_menu_events).
ENGINEER_PROMPT_BLOCKED = "engineer_prompt_blocked"
SLOTS = WORKFLOW["slots"]
# patrol.sh's slots verdict (#1582, slots.verdict_doc): what slot_reminders reads, how
# old it may be, and the slots_exit values that remind (11 a 待辦 to dispatch, 13 research
# tickets below the limit with nothing to dispatch).
SLOT_VERDICT = "slots-verdict.json"
VERDICT_TTL = 86400
# A 13 whose search for topics found nothing to open and still holds (#1892, the verdict's
# no_topic, judged by patrol.sh only): one reminder per Taipei day, from this hour on. The
# reminder is what makes the coordinator patrol, so the judged at can be over a day old when
# the next one is due, and older when GitHub was not read then. A 13 with a record, valid
# or not any more, is therefore stale only after 8 days: a day more than a record holds
# (slots.NO_TOPIC_TTL).
RESEARCH_EXIT = 13
DAILY_REMINDER_HOUR = 9
NO_TOPIC_VERDICT_TTL = 8 * 86400
# disk_guard.py's report (#1760); an alert older than a day is not news.
DISK_REPORT = "disk-guard.json"
DISK_TTL = 86400
# process_health.py's daily checks (#1762), read the same way.
HEALTH_HISTORY = "process-health.jsonl"
HEALTH_TTL = 86400
# A commitment past due and still not kept is an event again this often (#1894).
COMMITMENT_AGAIN = 86400
REMIND_EXITS = (11, RESEARCH_EXIT)
DAILY_START, DAILY_END = (
    int(t[:2]) * 60 + int(t[3:]) for t in WORKFLOW["daily_window"]
)
# The turn hook's state files (#595) and how long a turn may end without a comment
# before the coordinator is woken for it.
SESSIONS = "sessions"
WAITING_AFTER = 1800
REPO_URL = f"https://github.com/{WORKFLOW['github_owner']}/{WORKFLOW['github_repo']}"
ISSUE_URL = REPO_URL + "/issues/{}"
MERGE_STATES = ("CLEAN", "DIRTY", "BEHIND", "UNSTABLE")
# Mergeable states that add nothing to the CI result they come with (#440); DIRTY and
# BEHIND need work, and a state that changes after the CI result is news.
QUIET_MERGE_STATES = ("CLEAN", "UNSTABLE")
TAIPEI_OFFSET = 8 * 3600
# An Orca terminal handle: never one starting with "-", which orca would read as an
# option (the waker passes it as --terminal=<handle> as well, #338 review).
HANDLE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_-]*")
# What the coordinator does about it; the token lives in the env file (docs/ops/SETUP.md「容器內的 claude 與 gh 認證（.env）」).
# The message names that heading word for word; test_event_monitor checks it (#448).
GH_AUTH_ACTION = "請用本機 gh 在 #1 留言，請使用者換 GH_TOKEN（docs/ops/SETUP.md「容器內的 claude 與 gh 認證（.env）」）"

# Wake tiers (#711; the list decided on #711, comment 6880209185).
URGENT, NOW, BATCH = "urgent", "now", "batch"
TIER_LABEL = {URGENT: "急件", NOW: "立即", BATCH: "搭下一次"}
# A batch event wakes the coordinator at the latest this long after it was recorded.
BATCH_CAP = 900
# The branches of PRs that left the open list are kept this long (monitor-state.json).
GONE_BRANCH_DAYS = 7
# docs/WORKFLOW.md 留言類型: the first line starts with one of these.
COMMENT_TYPES = ("提問：", "決定：", "回報：", "review：", "統籌承諾：")
# 回報 comments that are echoes of what the coordinator just did.
ECHO_REPORTS = ("回報：開工", "回報：收到")
# The monitor's own 請開統籌 comment on #1 (stale() below words it).
MONITOR_COMMENT = "事件 monitor `tools/ops/monitor.sh` 自動留言"


def iso(epoch: float) -> str:
    return datetime.fromtimestamp(int(epoch), tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def epoch(text) -> float | None:
    """Seconds of an ISO time: Z or an offset, up to 7 fraction digits (PowerShell)."""
    if not isinstance(text, str):
        return None
    text = re.sub(r"(\.\d{6})\d+", r"\1", text.strip()).replace("Z", "+00:00")
    try:
        value = datetime.fromisoformat(text)
    except ValueError:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.timestamp()


def _lines(path: Path) -> list[dict]:
    """The objects of a JSON Lines file. A line cut off inside a character (a full disk) is
    skipped like any other: raised, it would stop every event of every poll (#1762)."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    out = []
    for line in text.splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            out.append(item)
    return out


def _append(path: Path, items: list[dict]) -> None:
    if not items:
        return
    text = "".join(json.dumps(i, ensure_ascii=False) + "\n" for i in items)
    # A run killed in the middle of a write leaves a partial last line. Start on a new
    # line, or the first item joins it and is skipped with it (#316 review B2).
    try:
        with open(path, "rb") as handle:
            handle.seek(-1, os.SEEK_END)
            if handle.read(1) != b"\n":
                text = "\n" + text
    except OSError:  # no file yet, or an empty one
        pass
    with open(path, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write_json(path: Path, value) -> None:
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    tmp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


class Queue:
    def __init__(self, logs: Path) -> None:
        self.logs = logs
        records = _lines(logs / EVENTS)
        self.events = [r for r in records if r.get("type") == "event"]
        self.wakes = [r for r in records if r.get("type") == "wake"]
        self.stales = {r.get("key") for r in records if r.get("type") == "stale"}
        # The monitor's own #1 comments: not a reason to wake (#711).
        self.stale_urls = {
            r.get("url")
            for r in records
            if r.get("type") == "stale" and isinstance(r.get("url"), str)
        }
        self.ids = {e.get("id") for e in self.events}
        self.done = {
            i
            for r in _lines(logs / DONE)
            if r.get("type") == "done"
            for i in r.get("ids") or []
        }
        state = _read_json(logs / STATE)
        self.state = state if isinstance(state, dict) else {}

    @property
    def seq(self) -> int:
        return max((e.get("seq") or 0 for e in self.events), default=0)

    def undone(self) -> list[dict]:
        return [e for e in self.events if e.get("id") not in self.done]

    def pending(self) -> list[dict]:
        """What the coordinator is woken for: quiet events left out (#440)."""
        return [e for e in self.undone() if not e.get("quiet")]

    def quiet(self) -> list[dict]:
        return [e for e in self.undone() if e.get("quiet")]

    def notified_upto(self) -> int:
        return max((w.get("upto") or 0 for w in self.wakes if w.get("ok")), default=0)

    def origin(self, now: float) -> str:
        return self.state.get("origin") or iso(now - FIRST_LOOK_BACK)

    def save_state(self, **changes) -> None:
        self.state.update(changes)
        _write_json(self.logs / STATE, self.state)


def _heartbeat(logs: Path) -> tuple[str, float | None, str]:
    """(terminal handle, written_at seconds, written_at text) of the coordinator."""
    beat = _read_json(logs / COORDINATOR_HEARTBEAT)
    if not isinstance(beat, dict):
        return "", None, ""
    handle = beat.get("terminal_handle")
    handle = handle if isinstance(handle, str) and HANDLE.fullmatch(handle) else ""
    at = beat.get("written_at") if isinstance(beat.get("written_at"), str) else ""
    return handle, epoch(at), at


def _short(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:10]


# --- events from each source -------------------------------------------------------


def ci_result(rollup) -> tuple[str, str] | None:
    """(run id, conclusion) of the PR's newest CI run once its required check finished.

    Only the newest run of the gate's workflow counts: a run cancelled by a newer one
    leaves a failed required job behind, and the newer run lists its required job only
    once the jobs it needs are done (seen on PR #328, 2026-10-28). So while the newest
    run has no finished required check there is no result yet. The run comes from
    newest_ci_run, which patrol's ci= reads as well (#740). It skips a run concurrency
    cancelled, whose required passes for the run kept (PR #842, #843); with every run
    cancelled the newest one's passed required is "cancelled", not success. Of that
    run's required checks the newest is run_gate's (latest_checks), as for ci=."""
    found = newest_ci_run(rollup)
    if found is None:
        return None
    _, newest = found
    gate = run_gate(rollup, newest)
    if not gate or (gate.get("status") or "").upper() != "COMPLETED":
        return None
    state = (gate.get("conclusion") or "unknown").lower()
    if state == "success" and cancelled_run(rollup, newest):
        state = "cancelled"
    return str(newest), state


def text_check_red(rollup) -> tuple[str, str] | None:
    """(run id, conclusion) of the PR's newest text check when it ended red, else None.

    The merge needs it as well as CI's required (#1758): the job `pr` of the workflow PR
    (.github/workflows/pr.yml) reads the body and the labels, and can be red on a green
    suite. Its green is no event of its own: the merge state then turns CLEAN, which is one
    only the first time for a head (pr_events), so after a red on a head already recorded
    CLEAN nothing says it is green again."""
    checks = [
        c
        for c in rollup or []
        if c.get("workflowName") == "PR" and c.get("name") == "pr"
    ]
    newest = next(iter(latest_checks(checks)), None)
    if newest is None or (newest.get("status") or "").upper() != "COMPLETED":
        return None
    state = (newest.get("conclusion") or "unknown").lower()
    return None if state == "success" else (str(run_id(newest)), state)


def pr_events(prs: list, previous: list) -> list[dict]:
    """Open, CI result, merge state, gone. CI is keyed by head commit, workflow run and
    conclusion: one run polled again is not new; a re-run that ends otherwise is."""
    out = []
    seen = set()
    for pr in prs:
        if not isinstance(pr, dict) or not isinstance(pr.get("number"), int):
            continue
        n = pr["number"]
        seen.add(n)
        ref, url = f"PR #{n}", pr.get("url") or ""
        sha = (pr.get("headRefOid") or "")[:12] or "-"
        title = one_line(pr.get("title") or "", 50)
        # The first CI result comes about 14 minutes later (median, #711): it rides on
        # that wake.
        out.append(
            make_event(
                f"pr:{n}", "pr_opened", ref, f"open PR：{title}", url, tier=BATCH
            )
        )
        result = ci_result(pr.get("statusCheckRollup"))
        if result:
            run, state = result
            out.append(
                make_event(
                    f"ci:{n}:{sha}:{run}:{state}",
                    "ci",
                    ref,
                    f"CI {state}（{sha[:7]}，run {run}）：{title}",
                    url,
                    tier=NOW if state == "success" else URGENT,
                )
            )
        text = text_check_red(pr.get("statusCheckRollup"))
        if text:
            run, state = text
            out.append(
                make_event(
                    f"ci:{n}:{sha}:{run}:{state}",
                    "ci",
                    ref,
                    f"pr 檢查（本文、label）{state}（{sha[:7]}，run {run}）：{title}",
                    url,
                    tier=URGENT,
                )
            )
        merge = pr.get("mergeStateStatus") or ""
        if merge in MERGE_STATES:
            out.append(
                make_event(
                    f"merge:{n}:{sha}:{merge}",
                    "merge_state",
                    ref,
                    f"mergeStateStatus={merge}（{sha[:7]}）：{title}",
                    url,
                    tier=URGENT if merge == "DIRTY" else NOW,
                )
            )
    for n in previous:
        if isinstance(n, int) and n not in seen:
            out.append(
                make_event(
                    f"pr_gone:{n}",
                    "pr_gone",
                    f"PR #{n}",
                    "已不在 open PR（合併或關閉）",
                    "",
                    quiet="pr_gone",
                )
            )
    return out


def quiet_merge_states(new: list[dict]) -> None:
    """Mark a new CLEAN or UNSTABLE merge state quiet when a new CI result of the same PR
    and head came in the same poll (#440). Keys: ci:<n>:<sha>:..., merge:<n>:<sha>:<state>."""
    heads = {tuple(e["id"].split(":")[1:3]) for e in new if e.get("kind") == "ci"}
    for e in new:
        if e.get("kind") != "merge_state":
            continue
        _, number, sha, state = e["id"].split(":", 3)
        if state in QUIET_MERGE_STATES and (number, sha) in heads:
            e["quiet"] = "merge_with_ci"
            e.pop("tier", None)


def comment_tier(text: str, number: str, monitor_own: bool) -> tuple[str, str | None]:
    """(tier, quiet reason) of a comment not marked by comment.sh; TEXT is the body, or
    its summary (the replay reads that), NUMBER the Issue or PR number."""
    if monitor_own or MONITOR_COMMENT in text:
        return NOW, "monitor_comment"
    if number == str(WORKFLOW["governance_issue"]):
        return URGENT, None
    first = text.lstrip()
    if first.startswith(ECHO_REPORTS):
        return NOW, "echo"
    if first.startswith("提問："):
        return URGENT, None
    if first.startswith("回報："):
        return BATCH, None
    if first.startswith(COMMENT_TYPES):
        return NOW, None
    return URGENT, None  # no type: the user, or someone who needs an answer


def comment_events(
    comments: list, origin: float, monitor_urls: set[str] | None = None
) -> list[dict]:
    """MONITOR_URLS: the monitor's own #1 comments (its stale lines)."""
    out = []
    for c in comments:
        if not isinstance(c, dict) or c.get("id") is None:
            continue
        created = c.get("created_at")
        # An old comment edited after the monitor started is not new.
        if (epoch(created) or 0) < origin:
            continue
        number = (c.get("issue_url") or "").rsplit("/", 1)[-1]
        body = c.get("body") or ""
        url = c.get("html_url") or ""
        if coordinator_comment(body):
            tier, quiet = NOW, "coordinator_comment"
        else:
            tier, quiet = comment_tier(body, number, url in (monitor_urls or set()))
        out.append(
            make_event(
                f"comment:{c['id']}",
                "comment",
                f"#{number}",
                one_line(without_mark(body)),
                url,
                at=created,
                quiet=quiet,
                tier=tier,
            )
        )
    return out


def gh_refused_events(now: float, refused: str | None) -> list[dict]:
    """GitHub refused the monitor's own gh call: one event per Taipei day, gh_auth:<day>.
    A project event source that sees a refused call too (stock-lab's watchdog,
    stock_lab_events.watchdog_events) gives its event the same id, so the day has one
    event whichever saw it first. The monitor cannot comment then (one GH_TOKEN), so the
    coordinator, woken, comments with its own gh (#338, Issue comment 6477434381)."""
    if refused is None:
        return []
    day = datetime.fromtimestamp(int(now) + TAIPEI_OFFSET, tz=timezone.utc)
    return [
        make_event(
            f"gh_auth:{day:%Y-%m-%d}",
            "gh_auth",
            "gh 認證",
            f"GitHub 拒絕 monitor 的 gh（{one_line(refused, 120)}）：{GH_AUTH_ACTION}",
            "",
            at=iso(now),
            tier=URGENT,
        )
    ]


def _task_rows(worktrees) -> list[tuple[str, str]]:
    """(name, branch now) per task worktree (coordinator_json.task_issue, #1799) of an
    Orca worktree listing. The name is its task/<n>-* branch; on another branch or
    detached (branch ""), the one its folder task-<n>-<slug> was made for, so switching
    a worktree's branch does not change the set. A row without a path (a listener
    from before #1799) goes by its branch alone."""
    rows = []
    for w in (worktrees.get("result") or {}).get("worktrees") or []:
        if not isinstance(w, dict):
            continue
        path = w.get("path") if isinstance(w.get("path"), str) else ""
        ref = w.get("branch") if isinstance(w.get("branch"), str) else ""
        issue = task_issue(path, ref)
        if issue is None:
            continue
        branch = ref.removeprefix("refs/heads/")
        name = branch
        if not on_task_branch(issue, branch):
            name = "task/" + folder_name(path)[len("task-") :]
        rows.append((name, branch))
    return sorted(rows)


def own_listing(worktrees, repo: str | None):
    """An Orca worktree listing with this project's rows alone (coordinator_json.own_rows,
    #1948): Orca lists every project's, and the slots and engineer events are this one's.
    REPO is its Orca repo id; None: the listing holds no other project's
    (wake_listener.py's /worktrees)."""
    result = worktrees.get("result") if isinstance(worktrees, dict) else None
    if not repo or not isinstance(result, dict):
        return worktrees
    rows = own_rows(result.get("worktrees") or [], repo)
    return {**worktrees, "result": {**result, "worktrees": rows}}


def task_worktree_count(worktrees) -> int | None:
    """The task worktrees of an Orca listing, or None when it was not read."""
    if not isinstance(worktrees, dict) or worktrees.get("ok") is not True:
        return None
    return len(_task_rows(worktrees))


def slot_events(
    worktrees: dict, state: dict, now: float, held: bool = False
) -> tuple[list[dict], dict]:
    """The slots event and the state to keep (#1582). The key is the set of task
    worktrees and when this poll first saw it (monitor-state.json slot_set,
    slot_set_since): back to a set seen before is a new event. Before #1582 it was the
    set alone, and on 2026-12-13 a set seen 8 hours earlier came back after a close and
    was dropped as a duplicate: nobody was woken for a night (#1582). Fewer worktrees
    than SLOTS, not HELD by the daily window (daily_hold); one found while held is
    recorded on the first poll after it (the key holds the time it was seen)."""
    rows = _task_rows(worktrees)
    key = _short(" ".join(name for name, _ in rows))
    since = state.get("slot_set_since")
    if state.get("slot_set") != key or not isinstance(since, str):
        since = iso(now)
    kept = {"slot_set": key, "slot_set_since": since}
    if len(rows) >= SLOTS or held:
        return [], kept
    names = (
        "、".join(
            name
            if name == now_on
            else f"{name}（在別的分支 {now_on or 'detached HEAD'}）"
            for name, now_on in rows
        )
        or "無"
    )
    event = make_event(
        f"slots:{key}:{since}",
        "slots",
        "並行名額",
        f"task worktree {len(rows)} 個（上限 {SLOTS}）：{names}",
        "",
        tier=NOW,
    )
    return [event], kept


def slot_reminders(
    verdict,
    state: dict,
    now: float,
    count: int | None,
    held: bool = False,
    seen=frozenset(),
) -> tuple[list[dict], str]:
    """The slots_reminder event (#1582) from patrol's last verdict
    (<logs>/slots-verdict.json, slots.verdict_doc) and the note monitor.sh logs.

    A verdict whose slots_exit is 11 (a 待辦 to dispatch) or 13 (research tickets below
    the limit, nothing to dispatch), also one held in the daily window (held "daily",
    patrol's exit 0 or 12 then), reminds once per Taipei hour (the key has the exit and
    the hour), while it is newer than the last change of the task worktree set, or
    that change left fewer than SLOTS. Not the handoff's exit 10, nor a run with this
    session's handoff marker (marker). Not while HELD by the daily window (daily_hold;
    the first poll after it has that hour's key).
    A patrol that could not judge the slots keeps the
    judged fields (unread_at, slots.verdict_doc), so not read never stops it. A
    verdict judged more than VERDICT_TTL ago reminds of nothing: the note
    slots_verdict=stale. One that cannot be read (half written, not JSON, fields
    missing) is no verdict.

    A 13 with a valid no_topic (#1892) reminds once per Taipei day (the key has the
    date), from DAILY_REMINDER_HOUR on, and not on a day that has a reminder of 13 in
    SEEN (the ids recorded so far), hourly ones included. A verdict without no_topic
    (an older patrol.sh) reminds hourly. With a record (its url), valid or not, the
    verdict is stale after NO_TOPIC_VERDICT_TTL instead."""
    if not isinstance(verdict, dict):
        return [], ""
    slots_exit, exit_code = verdict.get("slots_exit"), verdict.get("exit")
    at = epoch(verdict.get("at"))
    if (
        at is None
        or slots_exit not in REMIND_EXITS
        or exit_code == 10
        or verdict.get("marker") is True
    ):
        return [], ""
    no_topic = verdict.get("no_topic")
    recorded = (
        slots_exit == RESEARCH_EXIT
        and isinstance(no_topic, dict)
        and isinstance(no_topic.get("url"), str)
    )
    daily = recorded and no_topic.get("valid") is True
    if now - at > (NO_TOPIC_VERDICT_TTL if recorded else VERDICT_TTL):
        return [], "slots_verdict=stale"
    since = epoch(state.get("slot_set_since"))
    if since is not None and at < since and (count is None or count >= SLOTS):
        return [], ""
    if held:
        return [], ""
    local = datetime.fromtimestamp(int(now) + TAIPEI_OFFSET, tz=timezone.utc)
    key = f"slots_reminder:{slots_exit}:{local:%Y-%m-%d}"
    if not daily:
        key += f"T{local:%H}"
    elif local.hour < DAILY_REMINDER_HOUR or any(str(i).startswith(key) for i in seen):
        return [], ""
    free, research = verdict.get("free"), verdict.get("research_open")
    summary = f"名額空 {free if isinstance(free, int) else '?'} 個、" + (
        f"研究單 {research} 張" if isinstance(research, int) else "研究單未查完"
    )
    picks = verdict.get("dispatchable")
    if slots_exit == 11 and isinstance(picks, list) and picks:
        summary += "、可派 " + "、".join(f"#{n}" for n in picks if isinstance(n, int))
    summary += f"（patrol {_taipei_hm(at)} 判定 exit {slots_exit}）"
    if daily:
        summary += f"；已查過沒有可開的項目，每天提醒一次：{no_topic['url']}"
    return [
        make_event(
            key,
            "slots_reminder",
            "並行名額",
            summary,
            "",
            tier=NOW,
        )
    ], ""


def disk_events(report, now: float) -> list[dict]:
    """The disk_low event (#1760) of disk_guard.py's last report: below a limit even after
    a cleanup. The alert's id is kept while it lasts, so it wakes once. One that cannot
    be read is no alert."""
    alert = report.get("alert") if isinstance(report, dict) else None
    if not isinstance(alert, dict):
        return []
    id_, summary, at = alert.get("id"), alert.get("summary"), epoch(alert.get("at"))
    if not isinstance(id_, str) or not isinstance(summary, str) or at is None:
        return []
    if now - at > DISK_TTL:
        return []
    return [make_event(id_, "disk_low", "磁碟", summary, "", alert["at"], tier=NOW)]


def health_events(rows: list[dict], now: float) -> list[dict]:
    """The process_health event (#1762) of process_health.py's last daily check: what is
    over its limit or could not be read. One a day at most, with the next wake."""
    last = rows[-1] if rows else {}
    alert, at = last.get("alert"), epoch(last.get("at"))
    if not isinstance(alert, dict) or at is None or now - at > HEALTH_TTL:
        return []
    id_, summary = alert.get("id"), alert.get("summary")
    if not isinstance(id_, str) or not isinstance(summary, str):
        return []
    return [
        make_event(
            id_, "process_health", "流程健檢", summary, "", last["at"], tier=BATCH
        )
    ]


def _text(value, width: int) -> str:
    """VALUE on one line, "" when it is not text. A lone surrogate (a hand-edited \\ud800)
    is replaced: it cannot be written as UTF-8, and would fail the whole poll."""
    if not isinstance(value, str):
        return ""
    return one_line(value.encode("utf-8", "replace").decode("utf-8"), width)


def commitment_events(
    logs: Path, now: float, held: bool = False
) -> tuple[list[dict], str]:
    """The commitment_due events (#1894) of commit.sh's file, and why it, or some of its
    lines, could not be read ("" when all was; monitor.sh logs it once per reason).

    What is open is commitments.Book's answer, as `commit.sh list` prints it: not marked
    done, not replaced. The n-th reminder is due (n - 1) * COMMITMENT_AGAIN after the due.
    The key has the id, the due and n, so a commitment moved to another due (a new id, or
    a hand edit) is never taken for one already queued. A monitor that was down records
    the n of now alone. No event for:
      - no due: nothing to be late for; patrol lists it once its --after holds;
      - a due to come;
      - HELD by the daily window (daily_hold): the first poll after it has the same n, or
        the next one when that came due meanwhile;
      - a line that cannot be read: its due is not known; logged, and listed by patrol.
    Two open adds of one id and one due (a hand edit) share an event; patrol lists both."""
    try:
        rule = _commitments()
        if not (logs / rule.FILE).exists():
            return [], f"沒有承諾檔 {rule.FILE}"
        records, bad = rule.read(str(logs))
        late = [
            (at, c)
            for c in rule.Book(records).open
            if c.get("due") is not None and (at := rule._epoch(c["due"])) <= now
        ]
        out = [
            _commitment_due(c, at, now)
            for at, c in sorted(late, key=lambda item: item[0])
        ]
    except SOURCE_ERRORS as error:  # the poll's other events are recorded as ever
        return [], _reason(error)
    problem = ""
    if bad:
        more = f" 等 {len(bad)} 列" if len(bad) > 5 else ""
        problem = f"第 {'、'.join(map(str, bad[:5]))} 列{more}讀不懂，略過"
    return [] if held else out, problem


def _commitment_due(c: dict, at: float, now: float) -> dict:
    """The event of commitment C, due AT, at NOW (commitment_events)."""
    n = int((now - at) // COMMITMENT_AGAIN) + 1
    cid, issue = _text(c["id"], 40), c.get("issue")
    again = f"，已過 {n - 1} 天仍未兌現" if n > 1 else ""
    return make_event(
        f"commitment_due:{cid}:{c['due']}:{n}",
        "commitment_due",
        f"#{issue}" if isinstance(issue, int) else "#?",
        f"承諾 {cid} 到期（台北 {_taipei(at)}{again}）：{_text(c['text'], 120)}",
        _text(c.get("url"), 300),
        at=c["due"],
        tier=NOW,
    )


def topic_events(logs: Path, now: float, held: bool = False) -> tuple[list[dict], str]:
    """The topic_due event (#1969), one at most, and why it cannot be told ("" when it can;
    status_lines prints it). topic_request.wake judges it, with no gh call: a request for
    research topics can be made again on a new day, the time of the next batch has come, or
    a request sent was not accepted, or a claim needs a progress check, or the list has no
    candidate, or an exploration is to be claimed (again after two hours). Each has a key of
    its own, so each wakes once."""
    try:
        import topic_request  # needs this module (in_daily)

        found, problem = topic_request.wake(str(logs), int(now), held)
        url = ISSUE_URL.format(topic_request.LIST_ISSUE)
        ref = f"#{topic_request.LIST_ISSUE}"
        events = [
            make_event(
                f"topic_due:{key}",
                "topic_due",
                ref,
                _text(summary, 400),
                url,
                at=iso(now),
                tier=NOW,
            )
            for key, summary in found
        ]
    except SOURCE_ERRORS as error:  # the poll's other events are recorded as ever
        return [], _reason(error)
    return events, problem


def _taipei_hm(at: float) -> str:
    return f"{datetime.fromtimestamp(int(at) + TAIPEI_OFFSET, tz=timezone.utc):%H:%M}"


def daily_hold(now: float, open_until=None) -> tuple[bool, str | None]:
    """(nothing is dispatched at NOW, up to when the evening is open). The daily window of
    workflow.json, Taipei, unless the evening's daily has opened it (daily_gate.py, #1838);
    without that module the whole window. OPEN_UNTIL is what the last poll was told
    (monitor-state.json daily_open_until): up to then the log is not read again. Outside
    the window nothing is read."""
    t = datetime.fromtimestamp(int(now) + TAIPEI_OFFSET, tz=timezone.utc)
    if not DAILY_START <= t.hour * 60 + t.minute < DAILY_END:
        return False, None
    until = epoch(open_until)
    if until is not None and now < until <= now + (DAILY_END - DAILY_START) * 60:
        return False, open_until
    try:
        held, end = daily_gate.hold(datetime.fromtimestamp(now, tz=timezone.utc))
    except Exception:
        return True, None
    return held, iso(end.timestamp()) if end else None


def in_daily(now: float) -> bool:
    """daily_hold's first value (slots.py)."""
    return daily_hold(now)[0]


def gone_branches(
    state: dict, prs, now: float
) -> tuple[dict[str, str] | None, dict[str, str], set[str] | None]:
    """(open PR branches by number, gone branches with when they left, the gone set for
    the session events) after this poll (#711). A PR that was open in the last poll and
    is not now leaves its head branch in the gone map for GONE_BRANCH_DAYS; a branch
    with an open PR again is taken out. The set is None when the state had no map (a
    state that cannot be read, or the first poll since #711): then a waiting session
    stays batch, never quiet."""
    before = state.get("pr_branches")
    before = before if isinstance(before, dict) else {}
    known = isinstance(state.get("gone_branches"), dict)
    gone = (
        {
            b: at
            for b, at in (state.get("gone_branches") or {}).items()
            if isinstance(b, str)
            and isinstance(at, str)
            and now - (epoch(at) or 0) < GONE_BRANCH_DAYS * 86400
        }
        if known
        else {}
    )
    if not isinstance(prs, list):
        return None, gone, (set(gone) if known else None)
    current = {
        str(p["number"]): p.get("headRefName")
        for p in prs
        if isinstance(p, dict)
        and isinstance(p.get("number"), int)
        and isinstance(p.get("headRefName"), str)
    }
    for number, branch in before.items():
        if number not in current and isinstance(branch, str):
            gone[branch] = iso(now)
    for branch in current.values():
        gone.pop(branch, None)
    return current, gone, (set(gone) if known else None)


def task_branches(worktrees) -> set[str] | None:
    """The branches a session of a task worktree still there can have in its state file:
    each one's task/* branch and, switched away, the branch it is on now (#1799); None
    when the listing was not read."""
    if not isinstance(worktrees, dict) or worktrees.get("ok") is not True:
        return None
    return {b for row in _task_rows(worktrees) for b in row if b}


def _str(doc: dict, key: str) -> str:
    value = doc.get(key)
    return value if isinstance(value, str) else ""


def failed_tier(error: str) -> str:
    """A turn ended on an API error: a usage limit (the coordinator shares the account
    and waits too) rides on the next wake, any other error is urgent (#711)."""
    return BATCH if error == "rate_limit" else URGENT


def _session_event(
    doc, now: float, branches: set[str] | None, gone: set[str] | None = None
) -> dict | None:
    """One state file's event, or None; every field checked for its type (#595 review:
    a list for a branch made the whole record fail). GONE: the branches whose PR has
    left the open list; None when not known (then a waiting or ended session is batch,
    never quiet)."""
    if not isinstance(doc, dict):
        raise ValueError("not a JSON object")
    sid, ended, state = (
        _str(doc, "session_id"),
        _str(doc, "ended_at"),
        _str(doc, "state"),
    )
    at = epoch(ended) if ended else None
    if not sid or at is None:
        return None
    issue = doc.get("issue")
    issue = issue if isinstance(issue, int) and not isinstance(issue, bool) else None
    ref = f"#{issue}" if issue is not None else "工程師"
    url = ISSUE_URL.format(issue) if issue is not None else ""
    message = _str(doc, "last_message")
    head = one_line(message, 120) or "（沒有訊息）"
    quiet = None
    if state == "stopped" and doc.get("commented") is not True:
        if now - at <= WAITING_AFTER:
            return None
        tasks = doc.get("background_tasks")
        bg = (
            f"，背景工作 {tasks} 個"
            if isinstance(tasks, int) and not isinstance(tasks, bool) and tasks > 0
            else ""
        )
        kind = "engineer_waiting"
        summary = (
            f"工程師 session {sid[:8]} 回合結束 {int((now - at) // 60)} 分鐘未在"
            f" Issue／PR 留言{bg}：{head}"
        )
    elif state == "failed":
        kind = "engineer_failed"
        tier = failed_tier(_str(doc, "error"))
        details = one_line(_str(doc, "error_details"), 120)
        summary = (
            f"工程師 session {sid[:8]} 回合因 API 錯誤中斷"
            f"（{_str(doc, 'error') or 'unknown'}{'：' + details if details else ''}）：{head}"
        )
    elif state == "ended" and branches is not None and _str(doc, "branch") in branches:
        kind = "engineer_ended"
        summary = (
            f"工程師 session {sid[:8]} 已結束（{_str(doc, 'end_reason') or '?'}），"
            f"worktree 還在：{head}"
        )
    else:
        return None
    if kind != "engineer_failed":
        tier = BATCH
        if gone is not None and _str(doc, "branch") in gone:
            quiet = "task_pr_gone"
    event = make_event(
        f"{kind}:{sid}:{ended}",
        kind,
        ref,
        summary,
        url,
        at=ended,
        quiet=quiet,
        tier=tier,
    )
    if message:
        event["detail"] = message
    return event


def session_events(
    logs: Path, now: float, branches: set[str] | None, gone: set[str] | None = None
) -> tuple[list[dict], dict[str, str]]:
    """The turn hook's state files (#595) and the ones skipped, {"<file>:<mtime ns>":
    "<file> <reason>"}:
    a turn stopped without a comment more than WAITING_AFTER ago (engineer_waiting;
    commented null, the hook could not read the transcript, counts as no comment), a turn
    ended on an API error (engineer_failed, at once), a session ended while its task
    worktree is still there (engineer_ended; not in a poll without the listing). A file
    that cannot be read or makes this code fail is skipped alone: the poll's other events
    are recorded as ever."""
    out: list[dict] = []
    skipped: dict[str, str] = {}
    try:
        paths = sorted((logs / SESSIONS).glob("*.json"))
    except OSError as error:
        return out, {f"{SESSIONS}/": f"{SESSIONS}/ {one_line(str(error), 120)}"}
    for path in paths:
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            event = _session_event(doc, now, branches, gone)
        except Exception as error:  # any bad file is skipped alone
            try:
                key = f"{path.name}:{path.stat().st_mtime_ns}"
            except OSError:
                key = f"{path.name}:?"
            skipped[key] = (
                f"{path.name} {type(error).__name__}: {one_line(str(error), 120)}"
            )
            continue
        if event:
            out.append(event)
    return out, skipped


def engineer_menu_events(
    before, terminals, now: float, coordinator: str
) -> tuple[list[dict], dict | None]:
    """The engineer terminals at a permission or trust menu (#873) and the stretches
    kept in monitor-state.json (engineer_menus, by handle: since, branch, issue, command).
    TERMINALS is wake_listener.py's engineer_terminals answer; a terminal whose agentWait
    is an object (orca_wake.sh's rule for the coordinator, #720) is at a menu since the
    first poll that saw it there; null ends the stretch, so the next menu starts a new
    one; no agentWait (Orca cannot tell) keeps the stretch as it was; a terminal gone
    from the list is dropped. A stretch PROMPT_BLOCKED_AFTER long is one now event, its
    id the handle and the start. The coordinator's own terminal is left to #720's
    prompt_blocked. None for the menus when the list was not read: they stay as they
    were."""
    before = before if isinstance(before, dict) else {}
    if not isinstance(terminals, dict) or terminals.get("ok") is not True:
        return [], None
    rows = (terminals.get("result") or {}).get("terminals")
    if not isinstance(rows, list):
        return [], None
    menus: dict[str, dict] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        handle, branch = row.get("handle"), row.get("branch")
        if not (isinstance(handle, str) and HANDLE.fullmatch(handle)):
            continue
        branch = branch if isinstance(branch, str) else ""
        path = row.get("worktreePath")
        issue = task_issue(path if isinstance(path, str) else "", branch)
        if issue is None:
            continue
        if handle == coordinator:
            continue
        kept = before.get(handle)
        kept = kept if isinstance(kept, dict) and kept.get("branch") == branch else None
        if "agentWait" not in row:
            if kept and epoch(kept.get("since")) is not None:
                menus[handle] = kept
            continue
        if not isinstance(row["agentWait"], dict):
            continue
        entry = dict(kept) if kept and epoch(kept.get("since")) is not None else {}
        if not entry:
            entry = {
                "since": iso(now),
                "branch": branch,
                "issue": issue,
                "command": "",
            }
        command = row.get("command")
        if not entry.get("command") and isinstance(command, str):
            entry["command"] = one_line(command, 160)
        menus[handle] = entry
    events = []
    for handle, entry in sorted(menus.items()):
        since = epoch(entry["since"]) or now
        if now - since < PROMPT_BLOCKED_AFTER:
            continue
        issue = entry.get("issue")
        issue = (
            issue if isinstance(issue, int) and not isinstance(issue, bool) else None
        )
        events.append(
            make_event(
                f"{ENGINEER_PROMPT_BLOCKED}:{handle}:{entry['since']}",
                ENGINEER_PROMPT_BLOCKED,
                f"#{issue}" if issue is not None else "工程師",
                f"工程師 terminal {handle} 從 {entry['since']}（台北 {_taipei(since)}）"
                f"起停在權限或信任確認框 {int((now - since) // 60)} 分鐘："
                f"{entry.get('command') or '（讀不到命令）'}",
                ISSUE_URL.format(issue) if issue is not None else "",
                at=entry["since"],
                tier=NOW,
            )
        )
    return events, menus


def make_event(
    id_: str,
    kind: str,
    ref: str,
    summary: str,
    url: str,
    at=None,
    quiet=None,
    tier: str = NOW,
) -> dict:
    event = {
        "id": id_,
        "kind": kind,
        "ref": ref,
        "summary": summary,
        "url": url,
        "at": at,
    }
    if quiet:
        event["quiet"] = quiet
    else:
        event["tier"] = tier
    return event


def tier_of(event: dict) -> str:
    """A line written before #711 has no tier: it woke at once, as now."""
    tier = event.get("tier")
    return tier if tier in TIER_LABEL else NOW


def wake_due(
    unnotified: list[dict], new: list[dict], now: float, retry_due: bool
) -> bool:
    """Whether a poll wakes the coordinator (#711): an urgent event not notified yet, on
    every poll; a new now event; a now event, or a batch event recorded BATCH_CAP ago,
    when a failed wake is due again (or none failed). The replay
    (tools/ops/wake_replay.py) decides with this too."""
    tiers = [tier_of(e) for e in unnotified]
    if URGENT in tiers:
        return True
    if any(not e.get("quiet") and tier_of(e) == NOW for e in new):
        return True
    oldest = min(
        (epoch(e.get("detected_at")) or now for e in unnotified if tier_of(e) == BATCH),
        default=None,
    )
    capped = oldest is not None and now - oldest >= BATCH_CAP
    return retry_due and (NOW in tiers or capped)


# --- project event sources (#1460) -----------------------------------------------------
# What only one project has (stock-lab: its scheduler's job logs and its watchdog's
# log) is read by an event source: a module in tools/ops named in workflow.json
# event_sources (docs/ops/MONITOR.md 專案的事件來源, docs/ops/WORKFLOW_CONFIG.md). It has
#   STATUS                      ((key, label), ...): the status lines patrol.sh prints,
#                               in order
#   events(logs, origin, now)   the events (make_event, a tier each) of the files in LOGS
#                               (the monitor's --source-logs) at or after ORIGIN
#   status(logs)                {key: line}: the line of each STATUS key, kept in
#                               monitor-state.json jobs
# and may have (#1509)
#   replay_tier(event, memo)    for wake_replay.py: the tier of a stored event of its
#                               own, or None when the event is not its; MEMO is a dict
#                               kept for this source across the events, in queue order
# and (#1514)
#   HOST_PROGRAMS               ("name", ...): the programs a host runner needs on its PATH
#                               to read this source (stock-lab's docker); monitor_runner.sh
#                               install and trial ask for them (host-programs below)
# and (#1613)
#   calls()                     ((name, seconds, result), ...): the outside calls (docker
#                               and the like) this poll's events() and status() made;
#                               record prints them, with the source's own time, as `call`
#                               lines for monitor.sh's calls line (docs/ops/MONITOR.md
#                               每輪的呼叫耗時). Left out, or not of that shape: the
#                               source's own time alone
# A source learns who runs the monitor from MONITOR_RUNNER (monitor.sh --runner; unset
# without it): a host runner may have to read its files elsewhere (stock-lab's are in a
# container).
# A source that cannot be imported, lacks one of these or raises costs its own events
# and lines alone: the poll goes on, monitor.sh logs source_failed once per reason
# (monitor-state.json source_errors) and patrol.sh prints 事件來源 <name> 讀不到：<reason>.
SOURCE_PARTS = ("STATUS", "events", "status")
# The keys make_event gives an event; a source's event with any other key (the core's
# type, seq, detected_at among them) is refused, not merged.
EVENT_KEYS = frozenset({"id", "kind", "ref", "summary", "url", "at", "tier", "quiet"})
NO_SOURCES = "沒有設定事件來源（tools/ops/workflow.json event_sources）"
# What a source may raise and cost only itself: sys.exit() too (#1460 review).
SOURCE_ERRORS = (Exception, SystemExit)


def source_names() -> list[str]:
    """workflow.json event_sources, as workflow_config.event_sources() reads it."""
    names = WORKFLOW.get("event_sources")
    return list(names) if isinstance(names, list) else []


def _reason(error: BaseException) -> str:
    return one_line(f"{type(error).__name__}: {error}", 200)


def load_source(name: str):
    """(module, None), or (None, the reason it cannot be used). Only a module of this
    directory (tools/ops): a name that is not here is never one of the standard library
    or site-packages."""
    here = Path(__file__).resolve().parent
    if str(here) not in sys.path:
        sys.path.insert(0, str(here))
    # Run as a script this file is __main__: a source's "import event_queue" gets it,
    # not a second copy.
    if __name__ == "__main__":
        sys.modules.setdefault("event_queue", sys.modules[__name__])
    if not (here / f"{name}.py").is_file():
        return None, f"ModuleNotFoundError: {here.name}/{name}.py 不存在"
    try:
        module = importlib.import_module(name)
    except SOURCE_ERRORS as e:  # any error of the project's module
        return None, _reason(e)
    file = getattr(module, "__file__", None)
    if not file or Path(file).resolve().parent != here:
        return None, f"{name} 不是 {here.name} 底下的模組（{file}）"
    missing = [part for part in SOURCE_PARTS if not hasattr(module, part)]
    if missing:
        return None, f"缺少 {'、'.join(missing)}"
    return module, None


HOST_PROGRAM = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]*")


def host_programs() -> dict:
    """{program: [source, ...]} of every configured source's HOST_PROGRAMS, in order; a
    source without one needs none. ValueError with the reason when a source cannot be
    loaded or its HOST_PROGRAMS is not a list of program names: a host runner is not
    installed without a program its sources need (#1514)."""
    wanted: dict = {}
    for name in source_names():
        module, reason = load_source(name)
        if module is None:
            raise ValueError(f"事件來源 {name}：{reason}")
        programs = getattr(module, "HOST_PROGRAMS", ())
        if not isinstance(programs, (list, tuple)) or not all(
            isinstance(p, str) and HOST_PROGRAM.fullmatch(p) for p in programs
        ):
            raise ValueError(
                f"事件來源 {name}：HOST_PROGRAMS 要是程式名的陣列：{one_line(repr(programs), 120)}"
            )
        for program in programs:
            wanted.setdefault(program, [])
            if name not in wanted[program]:
                wanted[program].append(name)
    return wanted


def _event_error(item) -> str | None:
    """Why a source's event cannot be queued, or None."""
    if not isinstance(item, dict):
        return "事件不是物件"
    extra = sorted(set(item) - EVENT_KEYS)
    if extra:
        return f"事件有不認得的鍵 {'、'.join(map(str, extra))}"
    if not all(isinstance(item.get(k), str) for k in ("id", "kind", "ref", "summary")):
        return "事件的 id、kind、ref、summary 要是字串"
    if not isinstance(item.get("url"), str):
        return "事件的 url 要是字串"
    if item.get("at") is not None and not isinstance(item.get("at"), str):
        return "事件的 at 要是字串或 null"
    if not (isinstance(item.get("quiet"), str) or item.get("tier") in TIER_LABEL):
        return "事件要有 tier（urgent、now、batch）或 quiet"
    try:
        json.dumps(item, ensure_ascii=False)
    except (TypeError, ValueError) as e:
        return f"事件存不成 JSON：{e}"
    return None


CALL_NAME = re.compile(r"[A-Za-z0-9_.-]{1,40}")
CALL_RESULT = re.compile(r"ok|timeout|missing|exit-?\d{1,3}")


def _source_calls(module) -> list[tuple[str, float, str]]:
    """The source's calls() (#1613), the ones of the right shape; none without it."""
    try:
        made = list(module.calls()) if callable(getattr(module, "calls", None)) else []
    except SOURCE_ERRORS:
        return []
    out = []
    for item in made:
        if not (isinstance(item, (list, tuple)) and len(item) == 3):
            continue
        name, seconds, result = item
        if not (isinstance(name, str) and CALL_NAME.fullmatch(name)):
            continue
        if not (isinstance(result, str) and CALL_RESULT.fullmatch(result)):
            continue
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
            continue
        out.append((name, max(float(seconds), 0.0), result))
    return out


def source_results(logs: Path, origin: float, now: float, calls: list | None = None):
    """(events, jobs, errors) of every configured source: errors is {name: reason}. A
    source whose events or status lines cannot be used gives neither this poll. CALLS,
    when given, gets (name, seconds, result) of each source (source_<name>, ok or
    failed) and of the calls it made (_source_calls), #1613."""
    events: list[dict] = []
    jobs: dict = {}
    errors: dict = {}
    calls = [] if calls is None else calls
    for name in source_names():
        module, reason = load_source(name)
        if module is None:
            errors[name] = reason
            continue
        started = time.monotonic()
        try:
            found = list(module.events(logs, origin, now))
            for item in found:
                problem = _event_error(item)
                if problem:
                    raise ValueError(f"回傳的事件格式不對：{problem}")
            lines = module.status(logs)
            if not isinstance(lines, dict) or not all(
                isinstance(k, str) and isinstance(v, str) for k, v in lines.items()
            ):
                raise ValueError("status() 要回傳鍵與值都是字串的物件")
        except SOURCE_ERRORS as e:  # the poll goes on without this source
            errors[name] = _reason(e)
            continue
        finally:
            took = time.monotonic() - started
            calls += _source_calls(module)
            calls.append((f"source_{name}", took, "failed" if name in errors else "ok"))
        events += found
        jobs.update(lines)
    return events, jobs, errors


def source_status_lines(state: dict) -> list[str]:
    """The sources' lines of status_lines: each STATUS label with its monitor-state.json
    jobs line, or why the source has none."""
    names = source_names()
    if not names:
        return [NO_SOURCES]
    polled = state.get("polled_at") or "-"
    jobs = state.get("jobs") if isinstance(state.get("jobs"), dict) else {}
    errors = state.get("source_errors")
    errors = errors if isinstance(errors, dict) else {}
    out = []
    for name in names:
        reason = errors.get(name)
        if reason:
            out.append(f"事件來源 {name} 讀不到：{reason}（monitor {polled}）")
            continue
        module, reason = load_source(name)
        try:
            labels = [(str(k), str(v)) for k, v in module.STATUS] if module else None
        except SOURCE_ERRORS as e:
            labels, reason = None, _reason(e)
        if labels is None:
            out.append(f"事件來源 {name} 讀不到：{reason}")
            continue
        for key, label in labels:
            line = jobs.get(key) or "沒有紀錄（monitor 還沒輪詢過）"
            out.append(f"{label}（monitor {polled}）：{line}")
    return out


# --- subcommands -------------------------------------------------------------------


def _load(path: str | None):
    if not path:
        return None
    return _read_json(Path(path))


def record(
    logs: Path,
    now: float,
    prs,
    comments,
    worktrees,
    source_logs: Path | None = None,
    gh_refused: str | None = None,
    terminals=None,
    repo: str | None = None,
) -> str:
    q = Queue(logs)
    worktrees = own_listing(worktrees, repo)
    source_logs = source_logs or logs
    origin = q.origin(now)
    found: list[dict] = []
    calls: list = []
    source_found, jobs, source_errors = source_results(
        source_logs, epoch(origin) or 0, now, calls
    )
    errors_before = q.state.get("source_errors")
    errors_before = errors_before if isinstance(errors_before, dict) else {}
    state: dict = {
        "origin": origin,
        "polled_at": iso(now),
        "jobs": jobs,
        "source_errors": source_errors,
    }
    open_branches, gone, gone_set = gone_branches(q.state, prs, now)
    state["gone_branches"] = gone
    if open_branches is not None:
        state["pr_branches"] = open_branches
    if isinstance(prs, list):
        found += pr_events(prs, q.state.get("pr_numbers") or [])
        state["pr_numbers"] = [
            p["number"]
            for p in prs
            if isinstance(p, dict) and isinstance(p.get("number"), int)
        ]
        state["prs"] = [
            pr_line(p)
            for p in prs
            if isinstance(p, dict) and isinstance(p.get("number"), int)
        ]
        state["prs_at"] = iso(now)
    if isinstance(comments, list):
        found += comment_events(comments, epoch(origin) or 0, q.stale_urls)
        newest = max(
            (epoch(c.get("updated_at")) or 0 for c in comments if isinstance(c, dict)),
            default=0,
        )
        since = epoch(q.state.get("comments_since") or origin) or 0
        state["comments_since"] = iso(max(since, newest - CURSOR_OVERLAP))
    # The monitor's own refused call first: a source's gh_auth event of the same day
    # (stock-lab's watchdog) is then the one dropped, as before #1460.
    found += gh_refused_events(now, gh_refused)
    found += source_found
    held, state["daily_open_until"] = daily_hold(now, q.state.get("daily_open_until"))
    if isinstance(worktrees, dict) and worktrees.get("ok") is True:
        slot_found, slot_state = slot_events(worktrees, q.state, now, held)
        found += slot_found
        state.update(slot_state)
    reminders, slot_note = slot_reminders(
        _read_json(logs / SLOT_VERDICT),
        {**q.state, **state},
        now,
        task_worktree_count(worktrees),
        held,
        q.ids,
    )
    found += reminders
    found += disk_events(_read_json(logs / DISK_REPORT), now)
    found += health_events(_lines(logs / HEALTH_HISTORY), now)
    due, commitments_problem = commitment_events(logs, now, held)
    found += due
    problem_before = q.state.get("commitments_problem")
    state["commitments_problem"] = commitments_problem
    topics, state["topics_problem"] = topic_events(logs, now, held)
    found += topics
    sessions, skipped = session_events(logs, now, task_branches(worktrees), gone_set)
    found += sessions
    menu_events, menus = engineer_menu_events(
        q.state.get("engineer_menus"), terminals, now, _heartbeat(logs)[0]
    )
    found += menu_events
    if menus is not None:
        state["engineer_menus"] = menus
        state["engineer_menus_at"] = iso(now)
    new = []
    seq = q.seq
    for item in found:
        if item["id"] in q.ids:
            continue
        q.ids.add(item["id"])
        seq += 1
        # A source's event cannot hold type, seq or detected_at (EVENT_KEYS); the core's
        # come first, as the lines always had them.
        new.append({"type": "event", "seq": seq, "detected_at": iso(now), **item})
    quiet_merge_states(new)
    _append(logs / EVENTS, new)
    q.events += new
    q.save_state(**state)
    pending = q.pending()
    upto = q.notified_upto()
    unnotified = [e for e in pending if (e.get("seq") or 0) > upto]
    last = q.wakes[-1] if q.wakes else None
    retry_due = (
        last is None
        or last.get("ok")
        or now - (epoch(last.get("at")) or 0) >= WAKE_RETRY
    )
    # A quiet event does not bring a failed wake forward either (#440); the tiers
    # decide the rest (#711).
    wake = bool(unnotified) and wake_due(unnotified, new, now, retry_due)
    handle, _, _ = _heartbeat(logs)
    # monitor.sh logs them (session_skipped), each file once until it changes (by its
    # mtime), not on every poll; the poll goes on.
    logged = q.state.get("sessions_skipped")
    logged = (
        {k for k in logged if isinstance(k, str)} if isinstance(logged, list) else set()
    )
    for key, line in skipped.items():
        if key not in logged:
            print(f"session_skipped {line}")
    # monitor.sh logs them (source_failed), each source once per reason.
    for name, reason in source_errors.items():
        if errors_before.get(name) != reason:
            print(f"source_failed {name} {reason}")
    # monitor.sh logs it (commitments_failed), once per reason (#1894).
    if commitments_problem and commitments_problem != problem_before:
        print(f"commitments_failed {commitments_problem}")
    # monitor.sh puts them on its calls line (#1613).
    for name, seconds, result in calls:
        print(f"call {name} {seconds:.2f} {result}")
    q.save_state(sessions_skipped=sorted(skipped))
    if slot_note:
        print(f"note {slot_note}")  # monitor.sh puts it on the poll line (#1582)
    for item in new:
        quiet = f" quiet={item['quiet']}" if item.get("quiet") else ""
        print(
            f"event [{item['seq']}] {item['id']} {item['ref']} {item['summary']}{quiet}"
        )
    return (
        f"new={len(new)} pending={len(pending)} unnotified={len(unnotified)}"
        f" wake={int(wake)} terminal={handle or '-'}"
    )


def prompt_blocked_stop(
    q: Queue, handle: str, beat_at: float | None
) -> tuple[float, float, int] | None:
    """The coordinator terminal HANDLE at a permission or trust menu (#720): (first,
    last, count) of the prompt_blocked wakes in a row that end the wake records, all to
    HANDLE, with no coordinator heartbeat written in or after the second of the last
    one (times are whole seconds). None once the terminal is back (a later wake sent or
    not_idle, a heartbeat, another terminal)."""
    run = []
    for wake in reversed(q.wakes):
        if wake.get("detail") != PROMPT_BLOCKED or wake.get("terminal") != handle:
            break
        run.append(wake)
    if not run:
        return None
    first, last = epoch(run[-1].get("at")), epoch(run[0].get("at"))
    if first is None or last is None or (beat_at is not None and beat_at >= last):
        return None
    return first, last, len(run)


def _taipei(at: float) -> str:
    day = datetime.fromtimestamp(int(at) + TAIPEI_OFFSET, tz=timezone.utc)
    return day.strftime("%Y-%m-%d %H:%M")


def prompt_blocked_comment(
    logs: Path, handle: str, stop: tuple[float, float, int], pending: int
) -> tuple[str, str] | None:
    """(key, body) of the #1 comment for a coordinator at a menu (#720, STOP from
    prompt_blocked_stop), when its prompt_blocked wakes span PROMPT_BLOCKED_AFTER and
    number PROMPT_BLOCKED_WAKES; one per stop (its terminal and first wake)."""
    since, last, count = stop
    if last - since < PROMPT_BLOCKED_AFTER or count < PROMPT_BLOCKED_WAKES:
        return None
    key = f"{PROMPT_BLOCKED}:{handle}:{iso(since)}"
    body = (
        f"待使用者：統籌停在確認框。統籌 terminal `{handle}` 從 {iso(since)}"
        f"（台北 {_taipei(since)}）起停在權限或信任的確認框，最近一次喚醒在 {iso(last)}"
        f"（{int((last - since) // 60)} 分鐘、{count} 次喚醒都被擋），事件佇列有 {pending}"
        " 個未處理事件在等。請到那個 terminal 看確認框並自行選擇；monitor 不會替統籌選。"
        f"\n\n（事件 monitor `tools/ops/monitor.sh` 自動留言，同一次停住只留一則；"
        f"佇列 `{(logs / EVENTS).as_posix()}`。）"
    )
    return key, body


def stale(logs: Path, now: float, record_only: bool) -> str:
    q = Queue(logs)
    pending = q.pending()
    if not pending:
        return ""
    first = min(epoch(e.get("detected_at")) or now for e in pending)
    handle, beat_at, beat_text = _heartbeat(logs)
    planned = q.state.get("stale_planned") or []
    stop = prompt_blocked_stop(q, handle, beat_at) if handle else None
    if stop is not None:
        # The coordinator is there, at a menu: this comment, never 請開統籌 (#720).
        found = prompt_blocked_comment(logs, handle, stop, len(pending))
        if found is None:
            return ""
        key, body = found
        if key in q.stales or (record_only and key in planned):
            return ""
        return f"{key}\t{body}"
    if now - first < STALE_AFTER or (beat_at is not None and beat_at >= first):
        return ""
    key = f"heartbeat:{beat_text or 'none'}"
    if key in q.stales or (record_only and key in planned):
        return ""
    beat = (
        f"心跳最後寫於 {beat_text}（terminal {handle or '無'}）"
        if beat_text
        else "沒有心跳檔"
    )
    body = (
        f"待使用者：請開統籌。事件佇列有 {len(pending)} 個未處理事件，最早的在 {iso(first)}"
        f" 記錄（{int((now - first) // 60)} 分鐘前），統籌{beat}，之後沒有處理佇列。"
        f"開統籌照[統籌手冊「統籌 session」]({REPO_URL}/blob/master/docs/COORDINATOR.md#統籌-session)。"
        f"\n\n（事件 monitor `tools/ops/monitor.sh` 自動留言，同一心跳只留一則；佇列 `{(logs / EVENTS).as_posix()}`。）"
    )
    return f"{key}\t{body}"


def note_wake(logs: Path, now: float, ok: bool, terminal: str, detail: str) -> None:
    q = Queue(logs)
    _append(
        logs / EVENTS,
        [
            {
                "type": "wake",
                "at": iso(now),
                "ok": ok,
                "terminal": terminal,
                "upto": q.seq if ok else q.notified_upto(),
                "detail": detail,
            }
        ],
    )


def note_stale(logs: Path, now: float, key: str, url: str) -> None:
    if url == "-":
        q = Queue(logs)
        q.save_state(stale_planned=[*(q.state.get("stale_planned") or []), key][-20:])
        return
    _append(logs / EVENTS, [{"type": "stale", "at": iso(now), "key": key, "url": url}])


def beat(
    logs: Path,
    now: float,
    mode: str,
    gh_calls: str,
    pid: str,
    failed: bool,
    error: str,
    runner: str = "",
    host: str = "",
) -> None:
    """The watchdog reads it: a stale beat is a stopped monitor, and gh_failed_polls a
    monitor that polls but gets nothing from GitHub (logged out, say). RUNNER and HOST
    (#1509): who polled, written when a runner named itself (monitor.sh --runner)."""
    previous = _read_json(logs / BEAT)
    previous = previous if isinstance(previous, dict) else {}
    value = {
        "written_at": iso(now),
        "pid": pid,
        "mode": mode,
        "gh_calls": int(gh_calls),
    }
    count = previous.get("gh_failed_polls")
    count = count if isinstance(count, int) and count > 0 else 0
    if failed:
        value["gh_failed_polls"] = count + 1
        value["gh_failed_since"] = (count and previous.get("gh_failed_since")) or iso(
            now
        )
        value["gh_error"] = one_line(error, 200)
    else:
        value["gh_failed_polls"] = 0
    if runner:
        value["runner"] = runner
        value["host"] = host
    _write_json(logs / BEAT, value)


def _event_lines(events: list[dict], tiers: bool = False) -> list[str]:
    out = []
    for e in events:
        at = e.get("at") or e.get("detected_at") or ""
        label = f"{TIER_LABEL[tier_of(e)]} " if tiers else ""
        out.append(
            f"  {label}[{e.get('seq')}] {e.get('kind')} {e.get('ref')} {at}"
            f" {e.get('summary')}"
        )
        if e.get("url"):
            out.append(f"      {e['url']}")
        if e.get("detail"):
            # The engineer's whole last message (#595), one line per line of it.
            out.append("      最後一則訊息：")
            out += [f"        {line}" for line in str(e["detail"]).splitlines()]
    return out


def pending_lines(logs: Path) -> list[str]:
    q = Queue(logs)
    events, quiet = q.pending(), q.quiet()
    if events:
        seqs = [e.get("seq") for e in events]
        head = f"未處理事件：{len(events)} 個（seq {min(seqs)}～{max(seqs)}）"
        batch = [e for e in events if tier_of(e) == BATCH]
        if batch:
            # The batch events no wake has covered yet wake by the oldest one's cap.
            upto = q.notified_upto()
            waiting = [
                epoch(e.get("detected_at"))
                for e in batch
                if (e.get("seq") or 0) > upto and epoch(e.get("detected_at"))
            ]
            head += f"；搭下一次 {len(batch)} 個" + (
                f"，最晚 {iso(min(waiting) + BATCH_CAP)} 喚醒" if waiting else ""
            )
        out = [head]
        out += _event_lines(events, tiers=True)
    else:
        out = ["未處理事件：0 個"]
    if quiet:
        # Listed for reference until a --done covers them (#440); they woke nobody.
        seqs = [e.get("seq") for e in quiet]
        out.append(
            f"不喚醒的事件：{len(quiet)} 個（seq {min(seqs)}～{max(seqs)}；"
            "統籌自己的留言、PR 離開 open、與 CI 同輪的 CLEAN／UNSTABLE、monitor 自己的"
            " #1 留言、回報：開工／收到、PR 已離開 open 的工程師 session，不用處理，"
            "--done 一併標記）"
        )
        out += _event_lines(quiet)
    return out


def status_lines(logs: Path, now: float) -> list[str]:
    beat_doc = _read_json(logs / BEAT)
    at = epoch(beat_doc.get("written_at")) if isinstance(beat_doc, dict) else None
    if at is None:
        out = ["monitor：沒有心跳（monitor 未啟動，佇列不會更新）"]
    else:
        age = int(now - at)
        late = "，已停擺超過 10 分鐘" if age > 600 else ""
        failed = beat_doc.get("gh_failed_polls")
        if isinstance(failed, int) and failed > 0:
            late += f"，gh 連續 {failed} 輪失敗：{beat_doc.get('gh_error') or '?'}"
        # Who polled (#1509): a host runner names itself; a monitor without --runner (the
        # container's --once) writes neither field.
        runner = beat_doc.get("runner")
        who = (
            f"，{runner} @ {beat_doc.get('host') or '?'}"
            if isinstance(runner, str) and runner
            else ""
        )
        out = [
            f"monitor：{beat_doc['written_at']}（{age} 秒前，mode={beat_doc.get('mode')}{who}）{late}"
        ]
    state = Queue(logs).state
    if state.get("prs_at"):
        prs = state.get("prs") or []
        out.append(f"open PR（monitor {state['prs_at']}）：{len(prs)} 個")
        out += [f"  {line}" for line in prs]
    out += source_status_lines(state)
    if state.get("topics_problem"):
        out.append(f"找題叫醒：判定不了（{state['topics_problem']}），修好前不叫醒")
    return out


def done(logs: Path, now: float, session: str, targets: list[str]) -> list[str]:
    q = Queue(logs)
    undone = q.undone()
    ids: list[str] = []
    for t in targets:
        if t.isdigit():
            ids += [e["id"] for e in undone if (e.get("seq") or 0) <= int(t)]
        elif t in q.ids:
            ids.append(t)
        else:
            raise SystemExit(f"沒有這個事件：{t}")
    ids = list(dict.fromkeys(i for i in ids if i not in q.done))
    if ids:
        _append(
            logs / DONE,
            [{"type": "done", "at": iso(now), "session_id": session, "ids": ids}],
        )
    return [f"標記已處理：{len(ids)} 個"]


# The options of record and stale (#1509): (taking a value, flags).
OPTIONS = {
    "record": (
        (
            "--prs",
            "--comments",
            "--worktrees",
            "--source-logs",
            "--gh-refused",
            "--terminals",
            "--repo-id",
        ),
        (),
    ),
    "stale": ((), ("--record-only",)),
}


class UsageError(Exception):
    """An option the subcommand does not know, or one without its value."""


def options(command: str, rest: list[str]) -> dict:
    """{option: value (True for a flag)} of REST; UsageError names the option that is
    not one of COMMAND's or has no value. dict(zip(...)) dropped an unknown pair
    silently: an older monitor.sh's --job-logs left record reading the queue directory
    for the job logs, with no source_failed (#1432 決定 7589354009)."""
    values, flags = OPTIONS[command]
    out: dict = {}
    i = 0
    while i < len(rest):
        name = rest[i]
        if name in flags:
            out[name] = True
            i += 1
        elif name in values:
            if i + 1 >= len(rest):
                raise UsageError(f"{name} 缺值")
            out[name] = rest[i + 1]
            i += 2
        else:
            raise UsageError(f"不認得的選項 {name}")
    return out


def main(argv: list[str]) -> int:
    sys.stdout.reconfigure(newline="\n")
    if argv == ["host-programs"]:
        try:
            wanted = host_programs()
        except ValueError as e:
            print(f"event_queue.py host-programs：{e}", file=sys.stderr)
            return 2
        for program, sources in wanted.items():
            print(f"{program}\t{'、'.join(sources)}")
        return 0
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 64
    command, logs, rest = argv[0], Path(argv[1]), argv[2:]
    if command == "pending":
        print("\n".join(pending_lines(logs)))
        return 0
    now = float(rest.pop(0))
    try:
        opts = options(command, rest) if command in OPTIONS else {}
    except UsageError as e:
        print(f"event_queue.py {command}：{e}", file=sys.stderr)
        return 64
    if command == "since":
        q = Queue(logs)
        print(q.state.get("comments_since") or q.origin(now))
    elif command == "stale":
        out = stale(logs, now, bool(opts.get("--record-only")))
        if out:
            print(out)
    elif command == "record":
        print(
            record(
                logs,
                now,
                _load(opts.get("--prs")),
                _load(opts.get("--comments")),
                _load(opts.get("--worktrees")),
                Path(opts["--source-logs"]) if opts.get("--source-logs") else None,
                opts.get("--gh-refused"),
                _load(opts.get("--terminals")),
                opts.get("--repo-id"),
            )
        )
    elif command == "note-wake":
        note_wake(logs, now, rest[0] == "1", rest[1], rest[2])
    elif command == "note-stale":
        note_stale(logs, now, rest[0], rest[1])
    elif command == "beat":
        error, runner, host = (rest[4:] + ["", "", ""])[:3]
        beat(logs, now, rest[0], rest[1], rest[2], rest[3] == "1", error, runner, host)
    elif command == "status":
        print("\n".join(status_lines(logs, now)))
    elif command == "done":
        print("\n".join(done(logs, now, rest[0], rest[1:])))
    else:
        print(f"unknown command: {command}", file=sys.stderr)
        return 64
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
