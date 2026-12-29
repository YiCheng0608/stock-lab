"""The parallel task slots, counted by patrol.sh (#727; AGENTS.md 任務生命週期).

The rules are the 決定 on #727 (6882324819); docs/ops/COORDINATOR_REFERENCE.md 並行名額的判定 names them:

- A task is an Issue with a local worktree (`git worktree list`) whose folder is
  `task-<n>-*` or whose branch is `task/<n>-*` (coordinator_json.task_issue, #1799);
  several worktrees of one Issue are one task.
- 在別的分支: a worktree of the task that is not on a `task/<n>-*` branch now (another
  branch, or a detached HEAD) is being worked in, so the task is counted whatever its PR
  or its 等外部 says (#1799).
- 只等合併 (not counted): an open PR from the task's branch whose latest `review：`
  comment (with the coordinator mark) says on its first line 可合併，必修 0 項 and names a
  head `<sha>`; after that commit the PR holds only update-branch merge commits (two
  parents, committed by GitHub); the CI of the PR's head is not red; every worktree of the
  task is clean and its HEAD is one of the PR's commits. A PR merged with the worktree not
  closed yet is not counted either (已合併，等結案), nor a closed Issue with no open PR.
- 等外部 (not counted): the Issue's latest comment whose first line is
  `回報：等外部（head `<sha>`）：<事件>，預計 <YYYY-MM-DD HH:MM>（台北）`, while every
  worktree of the task is clean at that HEAD, no 提問 and no 回報 without the coordinator
  mark came after it, and the time it names has not passed.
- Everything else is counted, with its reason: 開發中 (no PR), review 中 (no review yet),
  有必修, CI 紅, and 判定不了 (why) when something could not be read.

Candidates, when a slot is free: the board's 待辦 items in board order (project 1,
POSITION), open `[任務]` Issues with no task worktree. One waits (有依賴) while GitHub's
blocked-by holds an open Issue, or the body's 依賴的任務／資料 line waits for an open
Issue or PR: a #n before a 後 in the same sentence (cut at 。；;) with 合併, 完成, 結案
or 驗收 between them (waited_refs), or for an event outside GitHub: a sentence marked
（外部） or (外部) (external_waits, #987), until the coordinator rewrites the mark (as
（已公告：<連結>）). A 待辦 of such waits only is not dispatchable: no 請派工, no exit 11.

One GraphQL call reads all of it, and the unanswered questions as well (QUERY keeps the
OpenQuestions name and every field coordinator_json.unanswered_questions reads, and #1's
body for governance_check, #807).

  query                      the GraphQL query (no stdin)
  report NOW WORKTREES STATUS [MONITOR_STATE [FIELDS]]
                             stdin is the answer, or nothing when GitHub was not read; NOW
                             is epoch seconds, WORKTREES a file with `git worktree list
                             --porcelain` ("" when git could not list it), STATUS a file
                             with "clean|dirty|unknown<TAB>path" per task worktree. Prints
                             the 名額 line, one line per task with the comment it was
                             decided on, and the 待辦 when a slot is free. When a slot is
                             free and a candidate can be dispatched, the last line is
                             "名額空缺 M 個，請派工：#n" and the exit is 11, or 0 in the
                             daily window (台北 daily_window of workflow.json, 21:30～23:30
                             by default), the line saying so. Exit 0
                             otherwise; 64 bad arguments. MONITOR_STATE is the monitor's
                             monitor-state.json: a task whose engineer terminal it saw at
                             a permission or trust menu is tagged 工程師停在確認框 in the
                             名額 line and its own line (#873). With a slot free, nothing
                             to dispatch and fewer than RESEARCH_LIMIT open research-loop
                             Issues (QUERY's research alias), outside the daily window,
                             the last line is "研究單 n／2 張，名額空 m 個，待辦沒有可派的單：
                             照 research-loop 開研究單" and the exit 13 (#1582); the count
                             not read is never 0. FIELDS, a 6th argument, is a file the
                             verdict's fields are written to (verdict_doc).
  verdict LOGS NOW EXIT FIELDS [MARKER [NO_TOPIC]]
                             write LOGS/slots-verdict.json (verdict_doc) through a
                             temporary file and os.replace; EXIT is patrol's, MARKER 1
                             when this session's handoff marker is there. FIELDS empty
                             (not judged) keeps the last judged fields. NO_TOPIC is the
                             first line no-topic-state printed. Exit 2 when it cannot be
                             written.
  no-topic LOGS NOW REPO URL
                             record that the research list was searched and nothing can be
                             opened (#1892): stdin is GitHub's answer for the comment URL.
                             Writes LOGS/no-topic.json (record_no_topic). Exit 65 when the
                             comment does not qualify, 2 when git cannot read the inputs
                             or the file cannot be written; nothing is written then.
  no-topic-state LOGS NOW REPO
                             whether that record still holds (no_topic_state); stdin is the
                             answer of `query`, or nothing. Prints the JSON for
                             verdict on the first line, and when it holds the note for the
                             research line on the second. Always exit 0.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from coordinator_json import (
    GATE,
    WORKFLOW,
    GOVERNANCE_FIELDS,
    PAGE,
    THREAD_FIELDS,
    cancelled_run,
    coordinator_comment,
    get,
    latest_checks,
    newest_ci_run,
    on_task_branch,
    one_line,
    run_id,
    task_worktree_rows,
)
from event_queue import RESEARCH_EXIT, SLOTS, epoch, in_daily, text_check_red

TAIPEI = timezone(timedelta(hours=8))
# The daily window in Taipei (workflow.json daily_window): no new work is dispatched in it,
# until the evening's daily has opened it (in_daily, daily_gate.py, #1838).
DAILY = "～".join(WORKFLOW["daily_window"])
VACANCY_EXIT = 11
# Open research-loop Issues at most (.claude/skills/research-loop/SKILL.md 1. 先看能不能開).
# With fewer, a slot free and no 待辦 to dispatch, the exit is RESEARCH_EXIT (#1582).
RESEARCH_LABEL = "research-loop"
RESEARCH_LIMIT = 2
# "Searched, nothing to open" (#1892, patrol.sh --no-topic): the Issue of the research list
# and what the first line of the coordinator's comment there says; the file in LOGS; the
# files whose content on NO_TOPIC_REF the search was made from; and how long it holds,
# after which the whole list is searched again.
RESEARCH_LIST_ISSUE = 1314
NO_TOPIC_WORDS = "沒有可開的項目"
NO_TOPIC = "no-topic.json"
NO_TOPIC_REF = "origin/master"
NO_TOPIC_INPUTS = (
    "docs/spec/evidence.md",
    "docs/DATA_SOURCES.md",
    "docs/ops/RESEARCH_DB.md",
    "tools/research/forward_watch.py",
    "tools/research/topic_index.json",
)
NO_TOPIC_TTL = 7 * 86400
# Commits of a PR read: the reviewed head is looked for among them.
COMMITS = 100
# Check runs of the head read: two runs of every job of ci.yml fit (a cancelled duplicate).
CONTEXTS = 60
# 待辦 items read and shown.
BOARD_PAGE = 20
SHOWN = 3
# Merged PRs read, newest first: a task's worktree is closed within about an hour of its
# merge (close_task.sh), and fewer than 30 PRs merge in that time. An older one falls to
# whether its Issue is closed (Issue 已關，等結案).
MERGED_PAGE = 30
# The thread fields are coordinator_json's (unanswered_questions reads them from the same
# answer), so the two queries cannot drift apart.
_THREAD = THREAD_FIELDS.format(n=PAGE)
QUERY = (
    "query OpenQuestions($owner:String!,$name:String!){"
    "repository(owner:$owner,name:$name){"
    f"{GOVERNANCE_FIELDS} "
    # The open research-loop Issues, counted (#1582), and their numbers for
    # topic_request.py (#1963): the same call, no other gh.
    f'research:issues(states:OPEN,labels:["{RESEARCH_LABEL}"],first:20)'
    "{totalCount nodes{number}} "
    # When the research list's body was last edited (#1892); a comment does not change it.
    f"researchList:issue(number:{RESEARCH_LIST_ISSUE}){{lastEditedAt}} "
    f"issues(states:OPEN,first:{PAGE}){{totalCount nodes{{{_THREAD}}}}}"
    f"pullRequests(states:OPEN,first:{PAGE}){{totalCount nodes{{{_THREAD} url "
    "headRefName headRefOid "
    f"commits(last:{COMMITS}){{totalCount nodes{{commit{{oid committer{{name email}} "
    "parents{totalCount}}}}"
    # The head's check runs, read once (not for every commit): CI 紅 is the `required`
    # run of the newest workflow run, or the newest text check `pr` (ci_red); detailsUrl and the workflow name are what
    # newest_ci_run reads to tell the runs apart (#817).
    f"tip:commits(last:1){{nodes{{commit{{statusCheckRollup{{state contexts(first:{CONTEXTS})"
    "{totalCount nodes{__typename ... on CheckRun{name conclusion startedAt detailsUrl "
    "checkSuite{workflowRun{workflow{name}}}}}}}}}}}}"
    f"merged:pullRequests(states:MERGED,first:{MERGED_PAGE},"
    "orderBy:{field:UPDATED_AT,direction:DESC}){nodes{number url headRefName}}}"
    # status:待辦 as GraphQL escapes: the query stays ASCII on any console code page.
    f"user(login:$owner){{projectV2(number:{WORKFLOW['project_number']}){{"
    f'items(first:{BOARD_PAGE},query:"is:open status:\\u5f85\\u8fa6",'
    "orderBy:{field:POSITION,direction:ASC}){totalCount nodes{content{__typename "
    "... on Issue{number title state url body milestone{title} "
    "blockedBy(first:10){totalCount nodes{number state}}}}}}}}"
    "}"
)

_REVIEW = re.compile(r"\s*review[：:]")
_MERGEABLE = re.compile(r"可合併，必修 0 項")
_MUST_FIX = re.compile(r"必修 ([1-9]\d*) 項")
_HEAD = re.compile(r"head `([0-9a-f]{7,40})`")
_QUESTION = re.compile(r"\s*提問[：:]")
_REPORT = re.compile(r"\s*回報[：:]")
_EXTERNAL = re.compile(r"\s*回報[：:]等外部")
_EXTERNAL_FULL = re.compile(
    r"\s*回報[：:]等外部（head `([0-9a-f]{7,40})`）[：:].*預計 "
    r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2})"
)
_DEPENDS = re.compile(r"依賴的任務／資料[：:](.*)")
_REF = re.compile(r"#(\d+)")
_SENTENCE = re.compile(r"[。；;]")
_WAIT_WORDS = ("合併", "完成", "結案", "驗收")
_EXTERNAL_MARK = ("（外部）", "(外部)")
# Characters of an external sentence shown in the 待辦 line.
EXTERNAL_WIDTH = 60
_GITHUB = ("GitHub", "noreply@github.com")


@dataclass
class Worktree:
    path: str
    branch: str  # "" when detached
    head: str
    state: str = "unknown"  # clean, dirty or unknown (git status could not run)
    away: str = ""  # why it is not on its task's branch now (#1799), or ""

    @property
    def where(self) -> str:
        return self.branch or f"detached HEAD {self.head[:7]}"


@dataclass
class Verdict:
    issue: int
    counted: bool
    reason: str
    link: str = ""
    worktrees: list = field(default_factory=list)


def task_worktrees(porcelain: str, status: dict[str, str]) -> dict[int, list[Worktree]]:
    tasks: dict[int, list[Worktree]] = {}
    for issue, branch, head, path in task_worktree_rows(porcelain):
        worktree = Worktree(path, branch, head, status.get(path, "unknown"))
        if not on_task_branch(issue, branch):
            worktree.away = f"在別的分支 {worktree.where}"
        tasks.setdefault(issue, []).append(worktree)
    return tasks


def _first_line(body: str) -> str:
    return ((body or "").lstrip("﻿").strip().splitlines() or [""])[0]


def _local_problem(worktrees: list[Worktree], heads) -> str:
    """Why the task's worktrees are not as the verdict needs, or ""; heads(sha) says
    whether a worktree's HEAD is allowed."""
    for w in worktrees:
        if w.away:
            return w.away
        if w.state == "unknown":
            return f"判定不了（讀不了 {w.branch} 的 git status）"
        if w.state == "dirty":
            return f"工作樹有沒 commit 的改動（{w.branch}）"
        if not heads(w.head):
            return f"本機 HEAD {w.head[:7]} 不是判定的 head（{w.branch}）"
    return ""


_RED = frozenset(
    {"FAILURE", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE"}
)


def _check(node: dict) -> dict:
    """A CheckRun of QUERY in the shape of gh --json statusCheckRollup, which
    newest_ci_run reads."""
    return {
        "name": node.get("name"),
        "conclusion": node.get("conclusion"),
        "startedAt": node.get("startedAt"),
        "detailsUrl": node.get("detailsUrl"),
        "workflowName": get(node, "checkSuite.workflowRun.workflow.name"),
    }


def _text_red(checks: list[dict]) -> bool:
    """The newest text check `pr` ended and is not green (event_queue.text_check_red). QUERY
    reads no status: a check run has a conclusion once it is COMPLETED."""
    return (
        text_check_red(
            {**c, "status": "COMPLETED" if c["conclusion"] else "IN_PROGRESS"}
            for c in checks
        )
        is not None
    )


def ci_red(pr: dict) -> bool:
    """One of the two checks the merge needs is red: the text check `pr`, which has a
    workflow of its own (#1758, _text_red), or `required`, read as follows.

    The `required` check run of the newest CI run of the PR's head failed. The
    rollup's own state is not used: a run cancelled by a newer one of the same head
    (concurrency) makes it FAILURE while `required` decides (docs/GUARDRAILS.md, PR
    #432). The newest run is newest_ci_run's, the run patrol's ci= (check_state) reads:
    while it has no `required` yet, or its `required` is still going, the CI is going,
    not red, even if the cancelled run's `required` failed (PR #816, 2026-11-16, #817).
    Of that run's `required` checks the newest is latest_checks's, as for ci= (a queued
    re-run with no time yet is the newest). Checks with no run id (no detailsUrl) are
    all taken. With no `required` among the runs read and more left, the rollup state
    decides (判定不了 is counted, PR #829 review 6926278317); with all read, not red.
    newest_ci_run skips a run concurrency cancelled (PR #842, #843); when every run read
    was cancelled, the newest one is red whatever its `required` says, as ci= is
    failure, but only with all read: with more left the kept run may be among those not
    read, so the rollup state decides (PR #845 review 7010099051)."""
    tip = get(pr, "tip.nodes") or []
    rollup = (get(tip[0], "commit.statusCheckRollup") or {}) if tip else {}
    contexts = rollup.get("contexts") or {}
    nodes = contexts.get("nodes") or []
    unread = (contexts.get("totalCount") or 0) > len(nodes)
    checks = [_check(n) for n in nodes if n.get("name")]
    if _text_red(checks):
        return True
    runs = [c for c in checks if c["name"] == GATE]
    newest = newest_ci_run(checks)
    if newest is not None and cancelled_run(checks, newest[1]):
        if unread:
            return (rollup.get("state") or "").upper() in ("FAILURE", "ERROR")
        return True
    if newest is not None:
        # A run id is unique in the repository (event_queue.ci_result compares it alone).
        runs = [c for c in runs if run_id(c) == newest[1]]
    if runs:
        return any(
            (c.get("conclusion") or "").upper() in _RED for c in latest_checks(runs)
        )
    if unread:
        return (rollup.get("state") or "").upper() in ("FAILURE", "ERROR")
    return False


def merge_only(pr: dict, worktrees: list[Worktree]) -> Verdict | str:
    """A not counted Verdict when the PR only waits to be merged, else the reason it is
    counted."""
    number = pr.get("number")
    if ci_red(pr):
        return f"CI 紅（PR #{number}）"
    comments = pr.get("comments") or {}
    reviews = [
        c
        for c in comments.get("nodes") or []
        if _REVIEW.match((c.get("body") or "").lstrip("﻿"))
        and coordinator_comment(c.get("body"))
    ]
    if not reviews:
        if (comments.get("totalCount") or 0) > len(comments.get("nodes") or []):
            return f"判定不了（PR #{number} 的留言超過 {PAGE} 則，沒讀到 review）"
        return f"review 中（PR #{number}）"
    review = reviews[-1]
    line, url = _first_line(review.get("body")), review.get("url") or ""
    must = _MUST_FIX.search(line)
    head = _HEAD.search(line)
    if not _MERGEABLE.search(line):
        why = (
            f"有必修 {must.group(1)} 項"
            if must
            else "最新 review 不是「可合併，必修 0 項」"
        )
        return f"{why}（PR #{number}；{url}）"
    if not head:
        return f"判定不了（review 第一行沒有 head：{url}）"
    commits = get(pr, "commits") or {}
    nodes = [n.get("commit") or {} for n in commits.get("nodes") or []]
    at = next(
        (
            i
            for i, c in enumerate(nodes)
            if (c.get("oid") or "").startswith(head.group(1))
        ),
        None,
    )
    if at is None:
        if (commits.get("totalCount") or 0) > len(nodes):
            return f"判定不了（review 的 head 不在 PR #{number} 最新 {COMMITS} 個 commit 裡）"
        return f"review 的 head {head.group(1)[:7]} 不在 PR #{number} 上（{url}）"
    for c in nodes[at + 1 :]:
        committer = c.get("committer") or {}
        if not (
            (get(c, "parents.totalCount") or 0) == 2
            and (committer.get("name"), committer.get("email")) == _GITHUB
        ):
            return f"review 後有新 commit {(c.get('oid') or '')[:7]}（PR #{number}；{url}）"
    oids = {c.get("oid") for c in nodes}
    problem = _local_problem(worktrees, lambda sha: sha in oids)
    if problem:
        return f"{problem}（PR #{number}；{url}）"
    return Verdict(0, False, f"只等合併（PR #{number}）", url)


def waits_external(thread: dict | None, worktrees: list[Worktree], now: int):
    """A not counted Verdict, the reason a declaration no longer holds, or None when
    the Issue has none."""
    if thread is None:
        return None
    nodes = get(thread, "comments.nodes") or []
    at = None
    for i, c in enumerate(nodes):
        if _EXTERNAL.match((c.get("body") or "").lstrip("﻿")):
            at = i
    if at is None:
        return None
    declared = nodes[at]
    url = declared.get("url") or ""
    match = _EXTERNAL_FULL.match(_first_line(declared.get("body")))
    if not match:
        return f"等外部宣告的格式不對（{url}）"
    for c in nodes[at + 1 :]:
        body = (c.get("body") or "").lstrip("﻿")
        if _QUESTION.match(body) or (
            _REPORT.match(body) and not coordinator_comment(body)
        ):
            return f"等外部宣告後又有{_first_line(body)[:3]}（{c.get('url') or ''}）"
    try:
        due = datetime.strptime(match.group(2), "%Y-%m-%d %H:%M").replace(tzinfo=TAIPEI)
    except ValueError:
        return f"等外部宣告的預計時點讀不懂（{url}）"
    if now > due.timestamp():
        return f"等外部已過預計時點 {match.group(2)}（{url}）"
    sha = match.group(1)
    problem = _local_problem(worktrees, lambda head: head.startswith(sha))
    if problem:
        return f"{problem}（等外部 {url}）"
    return Verdict(0, False, f"等外部（預計 {match.group(2)}）", url)


def decide(doc, tasks: dict[int, list[Worktree]], now: int) -> list[Verdict]:
    repo = get(doc, "data.repository") if doc is not None else None
    verdicts = []
    for issue in sorted(tasks):
        worktrees = tasks[issue]
        verdict = _decide_one(repo, issue, worktrees, now)
        verdict.issue, verdict.worktrees = issue, worktrees
        verdicts.append(verdict)
    return verdicts


def _decide_one(repo, issue: int, worktrees: list[Worktree], now: int) -> Verdict:
    if not repo:
        return Verdict(issue, True, "判定不了（GitHub 未查完）")
    away = next((w.away for w in worktrees if w.away), "")
    if away:
        return Verdict(issue, True, f"開發中，{away}")
    branches = {w.branch for w in worktrees}
    prs = repo.get("pullRequests") or {}
    issues = repo.get("issues") or {}
    open_prs = [p for p in prs.get("nodes") or [] if p.get("headRefName") in branches]
    thread = next(
        (t for t in issues.get("nodes") or [] if t.get("number") == issue), None
    )
    issues_complete = (issues.get("totalCount") or 0) <= len(issues.get("nodes") or [])
    reason = ""
    if open_prs:
        # Every open PR of the task must only wait for its merge, each checked against
        # the worktrees of its own branch; the first that does not gives the reason.
        results = [
            merge_only(pr, [w for w in worktrees if w.branch == pr.get("headRefName")])
            for pr in open_prs
        ]
        reason = next((r for r in results if not isinstance(r, Verdict)), "")
        if not reason:
            return results[0]
    elif (prs.get("totalCount") or 0) > len(prs.get("nodes") or []):
        return Verdict(issue, True, f"判定不了（open PR 超過 {PAGE} 個）")
    else:
        merged = next(
            (
                p
                for p in get(repo, "merged.nodes") or []
                if p.get("headRefName") in branches
            ),
            None,
        )
        if merged:
            return Verdict(
                issue,
                False,
                f"已合併，等結案（PR #{merged['number']}）",
                merged.get("url") or "",
            )
        if thread is None and issues_complete:
            return Verdict(issue, False, "Issue 已關，等結案")
    if thread is None and not issues_complete:
        unread = f"判定不了（open Issue 超過 {PAGE} 個，沒讀到等外部宣告）"
        return Verdict(issue, True, f"{reason}；{unread}" if reason else unread)
    external = waits_external(thread, worktrees, now)
    if isinstance(external, Verdict):
        return external
    if external:
        return Verdict(issue, True, external)
    return Verdict(issue, True, reason or "開發中（沒有 PR）")


def dependencies(item: dict, open_numbers: set[int] | None) -> list[str]:
    """What the 待辦 Issue waits for: "#n（blocked-by）", "#n（本文）" or
    "外部（本文）：<sentence>" (external_waits)."""
    waits = []
    blocked = item.get("blockedBy") or {}
    for node in blocked.get("nodes") or []:
        if node.get("state") == "OPEN":
            waits.append(f"#{node.get('number')}（blocked-by）")
    if (blocked.get("totalCount") or 0) > len(blocked.get("nodes") or []):
        waits.append("blocked-by 未讀完")
    for line in (item.get("body") or "").splitlines():
        match = _DEPENDS.search(line)
        if not match:
            continue
        for n in waited_refs(match.group(1)):
            if open_numbers is None:
                waits.append(f"#{n}（本文，open 與否未查完）")
            elif n in open_numbers and n != item.get("number"):
                waits.append(f"#{n}（本文）")
        waits += [f"外部（本文）：{s}" for s in external_waits(match.group(1))]
    return list(dict.fromkeys(waits))


def external_waits(text: str) -> list[str]:
    """The sentences of the 依賴 line (cut at 。, ；, ;) marked （外部） or (外部), on one
    line and cut at EXTERNAL_WIDTH (#987): an event outside GitHub, as in
    「櫃買中心公告實施日（外部）」. It waits until the coordinator rewrites the mark, as
    「（已公告：<連結>）」."""
    return [
        one_line(sentence, EXTERNAL_WIDTH)
        for sentence in _SENTENCE.split(text)
        if any(mark in sentence for mark in _EXTERNAL_MARK)
    ]


def waited_refs(text: str) -> list[int]:
    """The #n the 依賴 line waits for (PR #737 review 6882741345): in a sentence (cut at
    。, ；, ;), a #n before a 後 with 合併, 完成, 結案 or 驗收 between the two, as in
    「#725（登記）合併後派」 or 「#702 批 1 驗收後」. A #n named for reference (「#721
    （規格改版）」) or a 後 that is no wait (「#729 拿掉研究狀態標示後的版本」) is not."""
    refs = []
    for sentence in _SENTENCE.split(text):
        afters = [i for i, ch in enumerate(sentence) if ch == "後"]
        for ref in _REF.finditer(sentence):
            if any(
                any(word in sentence[ref.end() : at] for word in _WAIT_WORDS)
                for at in afters
                if at >= ref.end()
            ):
                refs.append(int(ref.group(1)))
    return refs


MENU_TAG = "［工程師停在確認框］"


def menu_notes(state, now: int) -> dict[int, str]:
    """By Issue, the engineer terminals the monitor last saw at a permission or trust
    menu (#873, monitor-state.json engineer_menus, event_queue.engineer_menu_events)."""
    menus = state.get("engineer_menus") if isinstance(state, dict) else None
    if not isinstance(menus, dict):
        return {}
    seen = state.get("engineer_menus_at")
    seen = seen if isinstance(seen, str) else "?"
    out: dict[int, list[str]] = {}
    for handle, entry in sorted(menus.items()):
        if not isinstance(entry, dict) or not isinstance(entry.get("issue"), int):
            continue
        since = entry.get("since") if isinstance(entry.get("since"), str) else ""
        try:
            start = datetime.fromisoformat(since.replace("Z", "+00:00")).timestamp()
            minutes = f" {int((now - start) // 60)} 分鐘"
        except ValueError:
            minutes = ""
        command = entry.get("command") if isinstance(entry.get("command"), str) else ""
        out.setdefault(entry["issue"], []).append(
            f"工程師停在確認框{minutes}（terminal {handle}，{since} 起，monitor {seen}"
            f" 讀到）：{one_line(command, 120) or '（讀不到命令）'}"
        )
    return {issue: "；".join(notes) for issue, notes in out.items()}


def report(
    doc,
    tasks: dict[int, list[Worktree]],
    now: int,
    menus: dict[int, str] | None = None,
    fields: dict | None = None,
) -> tuple[list[str], int]:
    """The lines and the exit; FIELDS, when given, gets what the verdict file holds
    (verdict_doc) once the slots are judged: nothing when GitHub, the board or the
    research count was not read. In the daily window an 11 or 13 printed only is
    slots_exit 11 or 13 with held "daily" (PR #1590 review 7685559250)."""
    lines, code, judged = _report(doc, tasks, now, menus or {})
    if fields is not None and judged is not None:
        fields.update({"slots_exit": code, "held": None, **judged})
    return lines, code


def _report(doc, tasks, now, menus):
    verdicts = decide(doc, tasks, now)
    counted = [v for v in verdicts if v.counted]
    free = max(SLOTS - len(counted), 0)
    unread = doc is None or get(doc, "data.repository") is None

    def tag(v: Verdict) -> str:
        return f"#{v.issue} {_short(v.reason)}{MENU_TAG if v.issue in menus else ''}"

    parts = []
    if counted:
        parts.append("算：" + "、".join(tag(v) for v in counted))
    others = [v for v in verdicts if not v.counted]
    if others:
        parts.append("不算：" + "、".join(tag(v) for v in others))
    head = f"名額：已用 {len(counted)}／{SLOTS}" + (
        f"（{'；'.join(parts)}）" if parts else ""
    )
    if unread:
        head += "（未查完：GitHub 沒讀到，不判定空額）"
    lines = [head]
    for v in verdicts:
        where = "、".join(w.where for w in v.worktrees)
        link = f" {v.link}" if v.link else ""
        menu = f"；{menus[v.issue]}" if v.issue in menus else ""
        lines.append(
            f"  #{v.issue} {'算' if v.counted else '不算'}：{v.reason}{link}（{where}）{menu}"
        )
    if unread:
        return lines, 0, None
    research = get(doc, "data.repository.research.totalCount")
    research = research if isinstance(research, int) else None
    if free == 0:
        return lines, 0, {"free": 0, "research_open": research, "dispatchable": []}
    board = get(doc, "data.user.projectV2.items")
    if doc.get("errors"):
        # A partial answer (gh exits 1 with data and errors): which part is missing is
        # not checked field by field, so no task is claimed dispatchable.
        paths = "、".join(
            ".".join(str(p) for p in e.get("path") or []) or "?"
            for e in doc["errors"]
            if isinstance(e, dict)
        )
        lines.append(f"名額空缺 {free} 個；待辦：未查完（GitHub 回部分錯誤：{paths}）")
        return lines, 0, None
    if board is None:
        lines.append(f"名額空缺 {free} 個；待辦：未查完（看板沒讀到）")
        return lines, 0, None
    repo = get(doc, "data.repository") or {}
    open_numbers = None
    if all(
        (repo.get(k) or {}).get("totalCount", 0)
        <= len((repo.get(k) or {}).get("nodes") or [])
        for k in ("issues", "pullRequests")
    ):
        open_numbers = {
            t.get("number")
            for k in ("issues", "pullRequests")
            for t in (repo.get(k) or {}).get("nodes") or []
        }
    ready, shown = [], []
    for node in board.get("nodes") or []:
        item = node.get("content") or {}
        title = item.get("title") or ""
        if (
            item.get("__typename") != "Issue"
            or item.get("state") != "OPEN"
            or not title.startswith("[任務]")
            or item.get("number") in tasks
        ):
            continue
        waits = dependencies(item, open_numbers)
        milestone = get(item, "milestone.title") or "無 milestone"
        status = f"有依賴，等 {'、'.join(waits)}" if waits else "可派"
        if not waits:
            ready.append(item["number"])
        if len(shown) < SHOWN or not waits and len(ready) <= free:
            shown.append(
                f"  #{item['number']} {status}［{milestone}］{one_line(title, 50)}"
            )
    more = (board.get("totalCount") or 0) - len(board.get("nodes") or [])
    lines.append(
        f"待辦（看板順序，前 {len(board.get('nodes') or [])} 張"
        + (f"，另有 {more} 張未讀" if more > 0 else "")
        + "）："
    )
    lines += shown or ["  （沒有可派的 [任務]）"]
    judged = {"free": free, "research_open": research, "dispatchable": ready[:free]}
    if not ready:
        if research is None:
            # Not read is never 0 (#1582): no research line, no exit 13, and no
            # verdict (the last one is kept, write_verdict).
            lines.append(
                f"名額空缺 {free} 個，待辦沒有可派的單；研究單：未查完"
                f"（沒讀到 {RESEARCH_LABEL} 的張數）"
            )
            return lines, 0, None
        if research >= RESEARCH_LIMIT:
            lines.append(f"名額空缺 {free} 個，待辦沒有可派的單")
            return lines, 0, judged
        if in_daily(now):
            lines.append(f"名額空缺 {free} 個，待辦沒有可派的單")
            return lines, 0, {**judged, "slots_exit": RESEARCH_EXIT, "held": "daily"}
        lines.append(
            f"研究單 {research}／{RESEARCH_LIMIT} 張，名額空 {free} 個，"
            f"待辦沒有可派的單：照 {RESEARCH_LABEL} 開研究單"
        )
        return lines, RESEARCH_EXIT, judged
    picks = "、".join(f"#{n}" for n in ready[:free])
    if in_daily(now):
        lines.append(
            f"名額空缺 {free} 個，請派工：{picks}（台北 {DAILY} daily 時段不派新工，只印出）"
        )
        return lines, 0, {**judged, "slots_exit": VACANCY_EXIT, "held": "daily"}
    lines.append(f"名額空缺 {free} 個，請派工：{picks}")
    return lines, VACANCY_EXIT, judged


def _short(reason: str) -> str:
    return reason.split("（", 1)[0]


def _status(text: str) -> dict[str, str]:
    out = {}
    for line in text.replace("\r", "").splitlines():
        state, _, path = line.partition("\t")
        if path:
            out[path] = state
    return out


def _read(path: str) -> str | None:
    if not path:
        return None
    with open(path, encoding="utf-8") as handle:
        return handle.read()


VERDICT = "slots-verdict.json"
# The fields of a verdict that judged the slots; kept as they were by a patrol that
# could not judge them (PR #1590 review 7685559250, must-fix 2).
JUDGED = (
    "at",
    "exit",
    "slots_exit",
    "held",
    "marker",
    "free",
    "research_open",
    "dispatchable",
)


def _iso(now: int) -> str:
    return datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write_json(logs: str, name: str, doc: dict) -> None:
    """Through a temporary file in LOGS and os.replace: a reader never sees half."""
    tmp = os.path.join(logs, f".{name}.tmp.{os.getpid()}")
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(doc, handle, ensure_ascii=False)
        os.replace(tmp, os.path.join(logs, name))
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def research_inputs(repo: str) -> dict[str, str] | None:
    """{path: blob} of NO_TOPIC_INPUTS on NO_TOPIC_REF, from the local git of REPO (no
    fetch, no gh); None when any of them cannot be read."""
    blobs = {}
    for path in NO_TOPIC_INPUTS:
        try:
            done = subprocess.run(
                ["git", "-C", repo, "rev-parse", f"{NO_TOPIC_REF}:{path}"],
                capture_output=True,
                text=True,
                timeout=10,
            )
        except (OSError, ValueError, subprocess.SubprocessError):
            return None
        blob = done.stdout.strip()
        if done.returncode or not re.fullmatch(r"[0-9a-f]{40,64}", blob):
            return None
        blobs[path] = blob
    return blobs


def no_topic_problem(comment, url: str, now: int) -> str:
    """Why GitHub's answer for the comment URL is not a "nothing to open" of the
    coordinator on the research list; "" when it is one."""
    if not isinstance(comment, dict) or comment.get("html_url") != url:
        return "GitHub 的回答不是這則留言"
    if not str(comment.get("issue_url")).endswith(f"/issues/{RESEARCH_LIST_ISSUE}"):
        return f"不是 #{RESEARCH_LIST_ISSUE} 的留言"
    body = comment.get("body")
    if not isinstance(body, str) or not coordinator_comment(body):
        return "沒有統籌標記（要用 comment.sh 留）"
    if NO_TOPIC_WORDS not in _first_line(body):
        return f"第一行沒有「{NO_TOPIC_WORDS}」"
    at = epoch(comment.get("created_at"))
    if at is None:
        return "讀不到留言時間"
    if now - at >= NO_TOPIC_TTL:
        return f"留言已滿 {NO_TOPIC_TTL // 86400} 天，要重找一次再留新的"
    return ""


def record_no_topic(logs: str, now: int, repo: str, url: str, comment) -> str:
    """Write LOGS/no-topic.json (#1892) and return "", or why it cannot be (nothing is
    written then). The caller has checked the comment (no_topic_problem). The NO_TOPIC_TTL
    counts from the comment (comment_at), so giving an old one again extends nothing."""
    inputs = research_inputs(repo)
    if inputs is None:
        return f"git 讀不到研究輸入在 {NO_TOPIC_REF} 的內容"
    doc = {
        "url": url,
        "comment_at": comment["created_at"],
        "at": _iso(now),
        "inputs": inputs,
    }
    try:
        _write_json(logs, NO_TOPIC, doc)
    except OSError as error:
        return f"{NO_TOPIC} 寫不進去：{error}"
    return ""


def list_edited(logs: str, answer) -> dict:
    """{"list_edited_at": when the research list's body was last edited, None for never}
    from QUERY's ANSWER; not read there, what the last verdict in LOGS had; {} when no
    patrol has read it yet."""
    issue = get(answer, "data.repository.researchList")
    if isinstance(issue, dict) and "lastEditedAt" in issue:
        return {"list_edited_at": issue["lastEditedAt"]}
    try:
        last = get(json.loads(_read(os.path.join(logs, VERDICT)) or "null"), "no_topic")
    except (OSError, ValueError):
        return {}
    if isinstance(last, dict) and "list_edited_at" in last:
        return {"list_edited_at": last["list_edited_at"]}
    return {}


def no_topic_state(logs: str, now: int, repo: str, answer=None) -> dict:
    """Whether the recorded "nothing to open" still holds: {"valid", "url", "reason"}
    and list_edited's list_edited_at. It does while every research input is as it was, the
    research list was not edited after the comment and the comment is younger than
    NO_TOPIC_TTL; anything that cannot be read is not valid (the hourly reminders), but
    GitHub not read this time keeps the last list_edited_at."""
    edited = list_edited(logs, answer)

    def no(reason: str, url=None) -> dict:
        return {"valid": False, "url": url, "reason": reason, **edited}

    try:
        doc = json.loads(_read(os.path.join(logs, NO_TOPIC)) or "null")
    except FileNotFoundError:
        return no("沒有紀錄")
    except (OSError, ValueError):
        return no("紀錄讀不懂")
    url = doc.get("url") if isinstance(doc, dict) else None
    at = epoch(doc.get("comment_at")) if isinstance(doc, dict) else None
    if not isinstance(url, str) or at is None:
        return no("紀錄讀不懂")
    if now - at >= NO_TOPIC_TTL:
        return no(f"已滿 {NO_TOPIC_TTL // 86400} 天", url)
    if not edited:
        return no(f"還沒讀到 #{RESEARCH_LIST_ISSUE} 本文的編輯時間", url)
    edited_at = edited["list_edited_at"]
    if edited_at is not None and (epoch(edited_at) is None or epoch(edited_at) > at):
        return no(f"#{RESEARCH_LIST_ISSUE} 本文在留言之後改過", url)
    inputs = research_inputs(repo)
    if inputs is None:
        return no("git 讀不到研究輸入", url)
    before = doc.get("inputs")
    if before != inputs:
        before = before if isinstance(before, dict) else {}
        changed = [p for p in inputs if before.get(p) != inputs[p]]
        return no("研究輸入變了：" + "、".join(changed), url)
    return {"valid": True, "url": url, "reason": None, **edited}


def verdict_doc(
    now: int, exit_code: int, fields: dict | None, marker: bool = False, previous=None
) -> dict:
    """What <logs>/slots-verdict.json holds (#1582): when (UTC ISO), patrol's exit, this
    session's handoff marker, and the slots' own verdict: slots_exit 0, 11 or 13, held
    "daily" when an 11 or 13 was printed only in the daily window, free, the open
    research-loop Issues and the 待辦 to dispatch. A patrol that could not judge the
    slots (GitHub, the board or the research count not read: FIELDS empty) keeps
    PREVIOUS's judged fields (None when there is none) and adds unread_at and
    unread_exit: not read is never a verdict of 0, and the monitor's 24 hours still
    count from the judged at."""
    if fields:
        doc = {
            "at": _iso(now),
            "exit": exit_code,
            "slots_exit": fields.get("slots_exit"),
            "held": fields.get("held"),
            "marker": marker,
            "free": fields.get("free"),
            "research_open": fields.get("research_open"),
            "dispatchable": fields.get("dispatchable"),
        }
        return doc
    previous = previous if isinstance(previous, dict) else {}
    doc = {k: previous.get(k) for k in JUDGED}
    doc.update(unread_at=_iso(now), unread_exit=exit_code)
    return doc


def write_verdict(
    logs: str,
    now: int,
    exit_code: int,
    fields_path: str,
    marker: bool = False,
    no_topic=None,
) -> None:
    """verdict_doc, with NO_TOPIC (no_topic_state, #1892) as this patrol judged it, also
    when the slots were not judged; not known is not valid."""
    try:
        fields = json.loads(_read(fields_path) or "null")
    except (OSError, ValueError):
        fields = None
    target = os.path.join(logs, VERDICT)
    previous = None
    if not (isinstance(fields, dict) and fields):
        try:
            previous = json.loads(_read(target) or "null")
        except (OSError, ValueError):
            previous = None
    doc = verdict_doc(
        now, exit_code, fields if isinstance(fields, dict) else None, marker, previous
    )
    doc["no_topic"] = (
        no_topic
        if isinstance(no_topic, dict)
        else {"valid": False, "url": None, "reason": "沒有判定"}
    )
    _write_json(logs, VERDICT, doc)


def _json(text: str):
    try:
        return json.loads(text)
    except ValueError:
        return None


def _main_no_topic(argv: list[str]) -> int:
    """no-topic and no-topic-state (#1892)."""
    if len(argv) != (5 if argv[0] == "no-topic" else 4) or not argv[2].isdigit():
        print(__doc__, file=sys.stderr)
        return 64
    logs, now, repo = argv[1], int(argv[2]), argv[3]
    if argv[0] == "no-topic-state":
        state = no_topic_state(logs, now, repo, _json(sys.stdin.read()))
        print(json.dumps(state))
        if state["valid"]:
            print(f"已查過，下次每日提醒：{state['url']}")
        return 0
    url, comment = argv[4], _json(sys.stdin.read())
    problem = no_topic_problem(comment, url, now)
    if problem:
        print(f"沒有記下：{problem}（{url}）", file=sys.stderr)
        return 65
    problem = record_no_topic(logs, now, repo, url, comment)
    if problem:
        print(f"沒有記下：{problem}", file=sys.stderr)
        return 2
    print(f"已記下「{NO_TOPIC_WORDS}」：{url}（下一次 patrol 起生效）")
    return 0


def main(argv: list[str]) -> int:
    sys.stdout.reconfigure(newline="\n")
    if argv[:1] == ["query"]:
        print(QUERY)
        return 0
    if argv[:1] in (["no-topic"], ["no-topic-state"]):
        return _main_no_topic(argv)
    if argv[:1] == ["verdict"]:
        if (
            len(argv) not in (5, 6, 7)
            or not argv[2].isdigit()
            or not argv[3].isdigit()
            or argv[5:6] not in ([], ["0"], ["1"])
        ):
            print(__doc__, file=sys.stderr)
            return 64
        try:
            write_verdict(
                argv[1],
                int(argv[2]),
                int(argv[3]),
                argv[4],
                argv[5:6] == ["1"],
                _json("".join(argv[6:])),
            )
        except OSError as error:
            print(f"slots-verdict.json：{error}", file=sys.stderr)
            return 2
        return 0
    if len(argv) not in (4, 5, 6) or argv[0] != "report" or not argv[1].isdigit():
        print(__doc__, file=sys.stderr)
        return 64
    now = int(argv[1])
    porcelain, status = _read(argv[2]), _read(argv[3]) or ""
    menus = {}
    if len(argv) >= 5 and argv[4]:
        try:
            menus = menu_notes(json.loads(_read(argv[4]) or "null"), now)
        except (OSError, ValueError):
            menus = {}  # no monitor state yet, or one being rewritten
    if porcelain is None:
        print("名額：判定不了（git worktree list 失敗，讀不到 task worktree）")
        return 0
    text = sys.stdin.read()
    try:
        doc = json.loads(text) if text.strip() else None
    except ValueError:
        doc = None
    if not isinstance(doc, dict) or get(doc, "data.repository") is None:
        doc = None
    fields: dict = {}
    lines, code = report(
        doc, task_worktrees(porcelain, _status(status)), now, menus, fields
    )
    if len(argv) == 6 and argv[5] and fields:
        try:
            with open(argv[5], "w", encoding="utf-8") as handle:
                json.dump(fields, handle)
        except OSError:
            pass  # the verdict file then says not judged
    for line in lines:
        print(line)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
