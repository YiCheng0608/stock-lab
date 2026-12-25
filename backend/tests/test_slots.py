"""tools/ops/slots.py: the parallel task slots patrol.sh prints (#727, 決定 6882324819).

Each verdict has a test (#727 AC-2): 開發中, 有必修, 只等合併, 只等合併 then a new push,
等外部, 等外部 then a change, 判定不了; then the vacancy line and exit code, and the daily
window. The 2026-11-15 00:36 (台北) state is replayed from what GitHub still holds
(#727 AC-3): the coordinator counted 3／3, the rules count 2／3 with one free.

The answers are built here in the shape of slots.QUERY's answer; patrol.sh's own run (one
gh call, the last line, exit 11 after the handoff's 10) is in test_coordinator_scripts.py.
"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from test_daily_gate import no_real_log  # noqa: E402, F401

OPS = Path(__file__).resolve().parents[2] / "tools" / "ops"
sys.path.insert(0, str(OPS))
try:
    import slots
finally:
    sys.path.remove(str(OPS))

MARK = "<!-- stock-lab:coordinator -->"
REPO = "https://github.com/YiCheng0608/stock-lab"
TAIPEI = timezone(timedelta(hours=8))
# 2026-11-15 10:00 台北: outside the daily window.
NOW = int(datetime(2026, 11, 15, 10, 0, tzinfo=TAIPEI).timestamp())
SHA_A = "a" * 40
SHA_B = "b" * 40
SHA_M = "c" * 40  # an update-branch merge commit


def _url(number: int, cid: int) -> str:
    return f"{REPO}/issues/{number}#issuecomment-{cid}"


def _comment(number: int, cid: int, body: str, coordinator: bool = False) -> dict:
    return {
        "url": _url(number, cid),
        "createdAt": "2026-11-15T01:00:00Z",
        "body": f"{body}\n\n{MARK}" if coordinator else body,
    }


def _commit(oid: str, merge: bool = False) -> dict:
    who = ("GitHub", "noreply@github.com") if merge else ("Eric Chen", "e@example.com")
    return {
        "commit": {
            "oid": oid,
            "committer": {"name": who[0], "email": who[1]},
            "parents": {"totalCount": 2 if merge else 1},
        }
    }


def _pr(
    number,
    branch,
    commits,
    comments=(),
    ci="SUCCESS",
    total=None,
    runs=None,
    nodes=None,
) -> dict:
    # The head's check runs, as QUERY reads them: by default one `required` run with
    # the conclusion ci (None while it runs); nodes gives QUERY's CheckRun nodes as they
    # are (with detailsUrl and the workflow, #817).
    if runs is None:
        runs = [("required", ci, "2026-11-15T01:00:00Z")]
    if nodes is None:
        nodes = [
            {
                "__typename": "CheckRun",
                "name": name,
                "conclusion": conclusion,
                "startedAt": at,
            }
            for name, conclusion, at in runs
        ]
    state = (
        "FAILURE"
        if any(n["conclusion"] not in (None, "SUCCESS") for n in nodes)
        else "SUCCESS"
    )
    return {
        "number": number,
        "state": "OPEN",
        "url": f"{REPO}/pull/{number}",
        "headRefName": branch,
        "headRefOid": commits[-1]["commit"]["oid"],
        "comments": {"totalCount": len(comments), "nodes": list(comments)},
        "commits": {
            "totalCount": total or len(commits),
            "nodes": list(commits),
        },
        "tip": {
            "nodes": [
                {
                    "commit": {
                        "statusCheckRollup": {
                            "state": state,
                            "contexts": {
                                "totalCount": len(nodes),
                                "nodes": nodes,
                            },
                        }
                    }
                }
            ]
        },
    }


def _issue(number: int, *comments: dict) -> dict:
    return {
        "number": number,
        "state": "OPEN",
        "comments": {"totalCount": len(comments), "nodes": list(comments)},
    }


def _todo(number, title="[任務] 下一張", body="", blocked=(), milestone="V1.1") -> dict:
    return {
        "content": {
            "__typename": "Issue",
            "number": number,
            "title": title,
            "state": "OPEN",
            "url": f"{REPO}/issues/{number}",
            "body": body,
            "milestone": {"title": milestone},
            "blockedBy": {
                "totalCount": len(blocked),
                "nodes": [{"number": n, "state": s} for n, s in blocked],
            },
        }
    }


def _answer(issues=(), prs=(), merged=(), board=(), research=2) -> dict:
    """QUERY's answer; RESEARCH open research-loop Issues (#1582; 2 is no exit 13)."""
    return {
        "data": {
            "repository": {
                "research": {"totalCount": research},
                "issues": {"totalCount": len(issues), "nodes": list(issues)},
                "pullRequests": {"totalCount": len(prs), "nodes": list(prs)},
                "merged": {"nodes": list(merged)},
            },
            "user": {
                "projectV2": {"items": {"totalCount": len(board), "nodes": list(board)}}
            },
        }
    }


def _tasks(*entries) -> dict:
    """entries: (issue, slug, head, state)."""
    porcelain = "worktree C:/repo\nHEAD " + "0" * 40 + "\nbranch refs/heads/master\n"
    status = {}
    for issue, slug, head, state in entries:
        path = f"C:/wt/task-{issue}-{slug}"
        porcelain += (
            f"\nworktree {path}\nHEAD {head}\nbranch refs/heads/task/{issue}-{slug}\n"
        )
        status[path] = state
    return slots.task_worktrees(porcelain, status)


def _one(answer, tasks, now=NOW) -> slots.Verdict:
    (verdict,) = slots.decide(answer, tasks, now)
    return verdict


def _review(number: int, cid: int, line: str) -> dict:
    return _comment(number, cid, f"{line}\n\n- 細節", coordinator=True)


OK_REVIEW = "review：PR #20 獨立 review（統籌 `abc`，非作者；head `aaaaaaa`）可合併，必修 0 項；CI 綠後由統籌合併"


# --- which worktree is a task's (#1799) ------------------------------------------------


def _listed(*entries) -> dict:
    """entries: (path, branch or None when detached), each clean at SHA_A."""
    porcelain = "\n".join(
        f"worktree {path}\nHEAD {SHA_A}\n"
        + (f"branch refs/heads/{branch}\n" if branch else "detached\n")
        for path, branch in entries
    )
    return slots.task_worktrees(porcelain, {path: "clean" for path, _ in entries})


WT = "/Users/me/orca/workspaces/stock-lab"


@pytest.mark.parametrize(
    ("branch", "where"),
    [
        ("local/1792-with-0086", "local/1792-with-0086"),
        (None, "detached HEAD aaaaaaa"),
    ],
)
def test_a_task_worktree_on_another_branch_is_in_development(branch, where) -> None:
    """#1799 AC-1: 2026-12-23 09:23 the engineer of #1792 was on local/1792-with-0086 and
    patrol printed 已用 2／3 with three tasks in work."""
    tasks = _listed(
        ("/Users/me/stock-lab", "master"),
        (f"{WT}/task-1791-round64-tool", "task/1791-round64-tool"),
        (f"{WT}/task-1792-adr-daily", branch),
        (f"{WT}/task-1794-home-first-load", "task/1794-home-first-load"),
    )
    assert sorted(tasks) == [1791, 1792, 1794]
    answer = _answer([_issue(n) for n in (1791, 1792, 1794)])
    lines, code = slots.report(answer, tasks, NOW)
    assert lines[0] == (
        "名額：已用 3／3（算：#1791 開發中、"
        f"#1792 開發中，在別的分支 {where}、#1794 開發中）"
    )
    assert f"  #1792 算：開發中，在別的分支 {where}（{where}）" in lines
    assert code == 0


def test_a_merge_only_pr_is_counted_while_its_worktree_is_on_another_branch() -> None:
    """#1799 AC-2: counted while switched away; back on task/<n>-* not counted again."""
    review = _review(20, 5, OK_REVIEW)
    answer = _answer([_issue(10)], [_pr(20, "task/10-x", [_commit(SHA_A)], [review])])
    away = _one(answer, _listed((f"{WT}/task-10-x", "docs/second-pr")))
    assert (away.counted, away.reason) == (True, "開發中，在別的分支 docs/second-pr")
    back = _one(answer, _listed((f"{WT}/task-10-x", "task/10-x")))
    assert (back.counted, back.reason) == (False, "只等合併（PR #20）")
    # A second worktree of the Issue switched away counts it as well.
    both = _listed((f"{WT}/task-10-x", "task/10-x"), (f"{WT}/task-10-y", "local/y"))
    assert _one(answer, both).reason == "開發中，在別的分支 local/y"


def test_a_worktree_on_another_branch_ends_waiting_external_and_merged() -> None:
    body = "回報：等外部（head `aaaaaaa`）：櫃買公告，預計 2026-11-16 10:00（台北）"
    tasks = _listed((f"{WT}/task-10-x", "local/x"))
    waiting = _answer([_issue(10, _comment(10, 7, body))])
    assert _one(waiting, _listed((f"{WT}/task-10-x", "task/10-x"))).counted is False
    assert _one(waiting, tasks).counted is True
    # overview.py asks waits_external itself: the declaration does not hold there either.
    thread = waiting["data"]["repository"]["issues"]["nodes"][0]
    found = slots.waits_external(thread, tasks[10], NOW)
    assert isinstance(found, str) and found.startswith("在別的分支 local/x")
    merged = _answer([_issue(10)], merged=[{"number": 20, "headRefName": "task/10-x"}])
    assert _one(merged, tasks).counted is True


@pytest.mark.parametrize(
    ("path", "branch", "issue"),
    [
        ("/Users/me/stock-lab", "master", None),
        ("/Users/me/stock-lab-release", None, None),
        (f"{WT}/docs-handbook", "docs/1799-handbook", None),
        (f"{WT}/my-task-10-x", "local/x", None),
        (f"{WT}/task-notes", "local/x", None),
        (f"{WT}/task-10", "local/x", None),
        ("/Users/me/task-10-x/repo", "local/x", None),
        (f"{WT}/wt", "task/10-x", 10),
        (f"{WT}/wt", "task/10", None),  # no slug: only the clean-up counts it
        (f"{WT}/task-10-x/", None, 10),
        ("C:\\wt\\task-10-x", "local/x", 10),
        ("C:\\wt\\Task-10-X\\", "local/x", 10),
        # Both name an Issue: the folder decides (dispatch.sh made it for that one).
        (f"{WT}/task-10-x", "task/11-y", 10),
    ],
)
def test_which_issue_a_worktree_belongs_to(path, branch, issue) -> None:
    """#1799 AC-2: what is no task's worktree is never counted."""
    assert list(_listed((path, branch))) == ([] if issue is None else [issue])


def test_a_worktree_on_another_issues_branch_is_away() -> None:
    v = _one(_answer([_issue(10)]), _listed((f"{WT}/task-10-x", "task/11-y")))
    assert (v.issue, v.reason) == (10, "開發中，在別的分支 task/11-y")


# --- each verdict (AC-2) --------------------------------------------------------------


def test_no_pr_is_in_development() -> None:
    v = _one(_answer([_issue(10)]), _tasks((10, "x", SHA_A, "clean")))
    assert (v.counted, v.reason) == (True, "開發中（沒有 PR）")


def test_a_review_with_must_fixes_is_counted_with_its_link() -> None:
    review = _review(
        20, 5, "review：PR #20 獨立 review（head `aaaaaaa`）必修 2 項；修完再說"
    )
    answer = _answer([_issue(10)], [_pr(20, "task/10-x", [_commit(SHA_A)], [review])])
    v = _one(answer, _tasks((10, "x", SHA_A, "clean")))
    assert v.counted and v.reason.startswith("有必修 2 項")
    assert review["url"] in v.reason


def test_a_pr_without_a_review_is_in_review() -> None:
    answer = _answer([_issue(10)], [_pr(20, "task/10-x", [_commit(SHA_A)])])
    v = _one(answer, _tasks((10, "x", SHA_A, "clean")))
    assert (v.counted, v.reason) == (True, "review 中（PR #20）")


def test_merge_only_is_not_counted_and_names_the_review() -> None:
    review = _review(20, 5, OK_REVIEW)
    answer = _answer([_issue(10)], [_pr(20, "task/10-x", [_commit(SHA_A)], [review])])
    v = _one(answer, _tasks((10, "x", SHA_A, "clean")))
    assert (v.counted, v.reason, v.link) == (False, "只等合併（PR #20）", review["url"])


def test_an_update_branch_merge_after_the_review_keeps_merge_only() -> None:
    review = _review(20, 5, OK_REVIEW)
    commits = [_commit(SHA_A), _commit(SHA_M, merge=True)]
    answer = _answer([_issue(10)], [_pr(20, "task/10-x", commits, [review])])
    # The local branch is still at the reviewed head: update-branch is remote only.
    assert not _one(answer, _tasks((10, "x", SHA_A, "clean"))).counted


def test_a_push_after_the_merge_only_review_is_counted() -> None:
    review = _review(20, 5, OK_REVIEW)
    commits = [_commit(SHA_A), _commit(SHA_B)]
    answer = _answer([_issue(10)], [_pr(20, "task/10-x", commits, [review])])
    v = _one(answer, _tasks((10, "x", SHA_B, "clean")))
    assert v.counted and v.reason.startswith("review 後有新 commit bbbbbbb")


@pytest.mark.parametrize(
    ("head", "state", "why"),
    [
        (SHA_A, "dirty", "工作樹有沒 commit 的改動"),
        (SHA_B, "clean", "本機 HEAD bbbbbbb 不是判定的 head"),
        (SHA_A, "unknown", "判定不了（讀不了 task/10-x 的 git status）"),
    ],
)
def test_local_changes_end_merge_only(head: str, state: str, why: str) -> None:
    review = _review(20, 5, OK_REVIEW)
    answer = _answer([_issue(10)], [_pr(20, "task/10-x", [_commit(SHA_A)], [review])])
    v = _one(answer, _tasks((10, "x", head, state)))
    assert v.counted and v.reason.startswith(why)


def test_a_red_ci_is_counted() -> None:
    review = _review(20, 5, OK_REVIEW)
    pr = _pr(20, "task/10-x", [_commit(SHA_A)], [review], ci="FAILURE")
    v = _one(_answer([_issue(10)], [pr]), _tasks((10, "x", SHA_A, "clean")))
    assert (v.counted, v.reason) == (True, "CI 紅（PR #20）")


def test_a_red_text_check_is_counted() -> None:
    """#1758: `pr` has a workflow of its own and the merge needs it, so with a green
    `required` its red is CI 紅, not 只等合併. The newest `pr` decides; one still running,
    or a check of that name from another workflow, is not red."""

    def check(name, workflow, run, conclusion) -> dict:
        return {
            "__typename": "CheckRun",
            "name": name,
            "conclusion": conclusion,
            "startedAt": f"2026-12-23T01:{run}:00Z",
            "detailsUrl": f"{REPO}/actions/runs/{run}/job/1",
            "checkSuite": {"workflowRun": {"workflow": {"name": workflow}}},
        }

    def verdict(*text):
        nodes = [check("required", "CI", 10, "SUCCESS"), *(check(*t) for t in text)]
        review = _review(20, 5, OK_REVIEW)
        pr = _pr(20, "task/10-x", [_commit(SHA_A)], [review], nodes=nodes)
        v = _one(_answer([_issue(10)], [pr]), _tasks((10, "x", SHA_A, "clean")))
        return v.counted, v.reason

    red, green = ("pr", "PR", 11, "FAILURE"), ("pr", "PR", 12, "SUCCESS")
    counted = (True, "CI 紅（PR #20）")
    assert verdict(red) == counted
    assert verdict(("pr", "PR", 11, "CANCELLED")) == counted
    assert verdict(("pr", "PR", 11, "SUCCESS"), ("pr", "PR", 12, "FAILURE")) == counted
    for text in ([green], [red, green], [red, ("pr", "PR", 12, None)],
                 [("pr", "Other", 11, "FAILURE")]):  # fmt: skip
        assert not verdict(*text)[0], text


def test_a_merged_pr_waits_for_close_task() -> None:
    merged = {"number": 20, "url": f"{REPO}/pull/20", "headRefName": "task/10-x"}
    v = _one(_answer(merged=[merged]), _tasks((10, "x", SHA_A, "clean")))
    assert (v.counted, v.reason) == (False, "已合併，等結案（PR #20）")


EXTERNAL = "回報：等外部（head `aaaaaaa`）：批 1 回補，預計 2026-11-16 08:00（台北）"


# PR #816's head 72038485 (#817): two CI runs, the first cancelled by the second. The
# first's `required` failed at 10:30:29Z; the second's started only at 10:39:16Z.
PR816 = json.loads(
    (Path(__file__).parent / "fixtures" / "ci_runs" / "pr816_72038485.json").read_text(
        encoding="utf-8"
    )
)
NEW_RUN = 43849450051


def _seen_at(at: str, runs=None, gate=None) -> list[dict]:
    """PR #816's check runs as GitHub showed them at the time at: a run not started yet
    is not listed, one not completed has no conclusion. gate replaces the conclusion of
    the newer run's `required`; runs keeps only those workflow runs."""
    seen = []
    for c in PR816["check_runs"]:
        if c["startedAt"] > at or (runs and c["run"] not in runs):
            continue
        conclusion = c["conclusion"] if c["completedAt"] <= at else None
        if gate and c["name"] == "required" and c["run"] == NEW_RUN:
            conclusion = gate
        seen.append({**c, "conclusion": conclusion})
    return seen


def _query_nodes(checks: list[dict]) -> list[dict]:
    """The checks as slots.QUERY reads them."""
    return [
        {
            "__typename": "CheckRun",
            "name": c["name"],
            "conclusion": c["conclusion"],
            "startedAt": c["startedAt"],
            "detailsUrl": f"{REPO}/actions/runs/{c['run']}/job/1",
            "checkSuite": {"workflowRun": {"workflow": {"name": PR816["workflow"]}}},
        }
        for c in checks
    ]


def _gh_rollup(checks: list[dict]) -> list[dict]:
    """The checks as gh pr list --json statusCheckRollup gives them to check_state (the
    monitor's poll that patrol's ci= prints)."""
    return [
        {
            "__typename": "CheckRun",
            "name": c["name"],
            "workflowName": PR816["workflow"],
            "status": "COMPLETED" if c["conclusion"] else "IN_PROGRESS",
            "conclusion": c["conclusion"] or "",
            "startedAt": c["startedAt"],
            "completedAt": c["completedAt"] if c["conclusion"] else None,
            "detailsUrl": f"{REPO}/actions/runs/{c['run']}/job/1",
        }
        for c in checks
    ]


# AC-1's four cases (#817), from PR #816's runs: (checks, CI 紅, patrol's ci=).
PR816_CASES = {
    # 10:35Z: the first run's `required` failed, the second has no `required` yet.
    "cancelled-failure-newer-run-going": (
        _seen_at("2026-11-16T10:35:00Z"),
        False,
        "pending",
    ),
    # 10:40Z: the second run's `required` passed.
    "newer-required-success": (_seen_at("2026-11-16T10:40:00Z"), False, "success"),
    # As 10:40Z, had the second run's `required` failed.
    "newer-required-failure": (
        _seen_at("2026-11-16T10:40:00Z", gate="FAILURE"),
        True,
        "failure",
    ),
    # One run only, its `required` failed.
    "one-run-required-failure": (
        _seen_at("2026-11-16T10:40:00Z", runs={NEW_RUN}, gate="FAILURE"),
        True,
        "failure",
    ),
}


@pytest.mark.parametrize("case", list(PR816_CASES))
def test_a_failed_required_of_a_cancelled_run_waits_for_the_newer_run(case) -> None:
    """#817 AC-1: from 10:30:29Z to 10:39:16Z on 2026-11-16 patrol printed CI 紅 for
    PR #816 (#811): the newest `required` by startedAt was the cancelled run's failure.
    Only the newest CI run's `required` decides; without one yet the CI is going."""
    checks, red, _ = PR816_CASES[case]
    assert any(c["name"] == "required" for c in checks)
    pr = _pr(20, "task/10-x", [_commit(SHA_A)], nodes=_query_nodes(checks))
    assert slots.ci_red(pr) is red
    v = _one(_answer([_issue(10)], [pr]), _tasks((10, "x", SHA_A, "clean")))
    assert (v.counted, v.reason == "CI 紅（PR #20）") == (True, red)


@pytest.mark.parametrize("case", list(PR816_CASES))
def test_patrols_ci_and_the_slots_agree_on_the_cancelled_run(case) -> None:
    """#817 AC-2: the PR line's ci= (check_state of the monitor's poll) and the slots'
    CI 紅 (ci_red of patrol's query) read the same runs the same way."""
    import coordinator_json

    checks, red, ci = PR816_CASES[case]
    pr = _pr(20, "task/10-x", [_commit(SHA_A)], nodes=_query_nodes(checks))
    assert coordinator_json.check_state(_gh_rollup(checks)) == ci
    assert slots.ci_red(pr) is red is (ci == "failure")


PR842 = json.loads(
    (Path(__file__).parent / "fixtures" / "ci_runs" / "pr842_1db353cd.json").read_text(
        encoding="utf-8"
    )
)["check_runs"]
PR842_CANCELLED, PR842_KEPT = 44524775078, 44524774753


def _pr842_nodes(runs=None, gate=None) -> list[dict]:
    """PR #842's check runs (#843) as slots.QUERY reads them: the higher id cancelled,
    its `required` SUCCESS. gate finishes the kept run with a `required` of that
    conclusion; runs keeps only those run ids."""
    rows = [c for c in PR842 if not runs or c["run"] in runs]
    if gate:
        rows = [
            {**c, "conclusion": c["conclusion"] or "SUCCESS"}
            if c["run"] == PR842_KEPT
            else c
            for c in rows
        ] + [
            {
                "name": "required",
                "run": PR842_KEPT,
                "conclusion": gate,
                "workflowName": "CI",
            }
        ]
    return [
        {
            "__typename": "CheckRun",
            "name": c["name"],
            "conclusion": c["conclusion"] or None,
            "startedAt": None,
            "detailsUrl": f"{REPO}/actions/runs/{c['run']}/job/{i}",
            "checkSuite": {"workflowRun": {"workflow": {"name": c["workflowName"]}}},
        }
        for i, c in enumerate(rows)
    ]


@pytest.mark.parametrize(
    ("runs", "gate", "red"),
    [
        (None, None, False),
        (None, "SUCCESS", False),
        (None, "FAILURE", True),
        ({PR842_KEPT}, "FAILURE", True),
        ({PR842_KEPT}, "SUCCESS", False),
        ({PR842_CANCELLED}, None, True),
    ],
    ids=[
        "kept-going",
        "kept-success",
        "kept-failure",
        "one-run-failure",
        "one-run-success",
        "all-cancelled",
    ],
)
def test_the_slots_read_the_run_concurrency_kept(runs, gate, red) -> None:
    """#843 AC-3: on PR #842 the run concurrency cancelled had the higher id, and its
    `required` passed (#421). CI 紅 reads the kept run, as ci= does: before the fix a
    failed kept run was not red. Every run cancelled is red, as ci= is failure."""
    pr = _pr(20, "task/10-x", [_commit(SHA_A)], nodes=_pr842_nodes(runs, gate))
    assert slots.ci_red(pr) is red


def test_only_the_cancelled_run_read_with_more_left_falls_back_to_the_rollup() -> None:
    """PR #845 review 7010099051 必修 1: more check runs than CONTEXTS, and those read are
    all of the run concurrency cancelled; the kept run may be among those not read, so
    the rollup state decides (判定不了, as #829), not CI 紅. With all read it is red."""
    nodes = _pr842_nodes({PR842_CANCELLED})
    pr = _pr(20, "task/10-x", [_commit(SHA_A)], nodes=nodes)
    rollup = pr["tip"]["nodes"][0]["commit"]["statusCheckRollup"]
    rollup["contexts"]["totalCount"] = len(nodes)
    assert slots.ci_red(pr)
    rollup["contexts"]["totalCount"] = len(nodes) + 1
    rollup["state"] = "PENDING"
    assert not slots.ci_red(pr)
    rollup["state"] = "FAILURE"
    assert slots.ci_red(pr)


def test_a_newer_runs_required_not_read_falls_back_to_the_rollup() -> None:
    """PR #829 review 6926278317 必修 1: more check runs than CONTEXTS. The newest run's
    `required` is not among those read, so the rollup state decides (判定不了 is
    counted); with every run read and no `required` of that run, it is going."""
    checks = _seen_at("2026-11-16T10:40:00Z")
    # The cancelled run's `required` failure is read, the newer run's `required` is not.
    read = [c for c in checks if c["name"] != "required" or c["run"] != NEW_RUN]
    assert any(c["name"] == "required" for c in read)
    nodes = _query_nodes(read)
    pr = _pr(20, "task/10-x", [_commit(SHA_A)], nodes=nodes)
    rollup = pr["tip"]["nodes"][0]["commit"]["statusCheckRollup"]
    assert not slots.ci_red(pr)
    rollup["contexts"]["totalCount"] = len(nodes) + 1
    rollup["state"] = "FAILURE"
    assert slots.ci_red(pr)
    rollup["state"] = "PENDING"
    assert not slots.ci_red(pr)


def test_a_queued_rerun_of_required_is_newer_than_its_failure() -> None:
    """PR #829 review 6926278317 必修 2: gh run rerun --failed queues a new `required` in
    the same run, with no startedAt yet. Like check_state (latest_checks), the queued
    one is the newest: neither says red."""
    import coordinator_json

    checks = _seen_at("2026-11-16T10:40:00Z", gate="FAILURE")
    gate = next(c for c in checks if c["name"] == "required" and c["run"] == NEW_RUN)
    checks.append({**gate, "conclusion": None, "startedAt": None, "completedAt": None})
    pr = _pr(20, "task/10-x", [_commit(SHA_A)], nodes=_query_nodes(checks))
    assert not slots.ci_red(pr)
    assert coordinator_json.check_state(_gh_rollup(checks)) == "pending"


def test_a_check_without_its_workflow_run_is_kept_by_its_run_id() -> None:
    """PR #829 review 6926278317 建議 1: the `required` of the newest run is known by its
    run id alone; a node whose checkSuite.workflowRun is null still decides."""
    checks = _seen_at("2026-11-16T10:40:00Z", gate="FAILURE")
    nodes = _query_nodes(checks)
    for n in nodes:
        if n["name"] == "required" and f"/runs/{NEW_RUN}/" in n["detailsUrl"]:
            n["checkSuite"] = {"workflowRun": None}
    pr = _pr(20, "task/10-x", [_commit(SHA_A)], nodes=nodes)
    assert slots.ci_red(pr)


def test_the_query_reads_the_workflow_run_of_each_check() -> None:
    """ci_red tells the runs apart by what newest_ci_run reads (#817), in patrol's one
    gh call."""
    assert "detailsUrl checkSuite{workflowRun{workflow{name}}}" in slots.QUERY


def test_waiting_external_is_not_counted_and_names_the_declaration() -> None:
    declared = _comment(10, 7, EXTERNAL)
    v = _one(_answer([_issue(10, declared)]), _tasks((10, "x", SHA_A, "clean")))
    assert (v.counted, v.reason, v.link) == (
        False,
        "等外部（預計 2026-11-16 08:00）",
        declared["url"],
    )


@pytest.mark.parametrize(
    ("later", "head", "state", "now", "why"),
    [
        ((), SHA_B, "clean", NOW, "本機 HEAD bbbbbbb 不是判定的 head"),
        ((), SHA_A, "dirty", NOW, "工作樹有沒 commit 的改動"),
        (("提問：要不要改？",), SHA_A, "clean", NOW, "等外部宣告後又有提問"),
        (("回報：批 1 完成",), SHA_A, "clean", NOW, "等外部宣告後又有回報"),
        (
            (),
            SHA_A,
            "clean",
            int(datetime(2026, 11, 16, 8, 1, tzinfo=TAIPEI).timestamp()),
            "等外部已過預計時點 2026-11-16 08:00",
        ),
    ],
)
def test_a_change_after_waiting_external_counts_again(
    later, head, state, now, why
) -> None:
    comments = [_comment(10, 7, EXTERNAL)]
    comments += [_comment(10, 8 + i, body) for i, body in enumerate(later)]
    v = _one(_answer([_issue(10, *comments)]), _tasks((10, "x", head, state)), now)
    assert v.counted and v.reason.startswith(why), v.reason


def test_the_coordinators_report_after_the_declaration_keeps_it() -> None:
    comments = [
        _comment(10, 7, EXTERNAL),
        _comment(10, 8, "回報：統籌看過批 1 進度", coordinator=True),
    ]
    v = _one(_answer([_issue(10, *comments)]), _tasks((10, "x", SHA_A, "clean")))
    assert not v.counted


def test_a_declaration_out_of_format_is_counted() -> None:
    declared = _comment(10, 7, "回報：等外部：批 1 回補，明天早上")
    v = _one(_answer([_issue(10, declared)]), _tasks((10, "x", SHA_A, "clean")))
    assert v.counted and v.reason.startswith("等外部宣告的格式不對")


def test_github_not_read_counts_every_task_and_claims_no_vacancy() -> None:
    lines, code = slots.report(None, _tasks((10, "x", SHA_A, "clean")), NOW)
    assert code == 0
    assert lines[0].startswith("名額：已用 1／3（算：#10 判定不了")
    assert "未查完" in lines[0]
    assert not any(line.startswith("名額空缺") for line in lines)


def test_a_reviewed_head_beyond_the_commits_read_cannot_be_decided() -> None:
    review = _review(20, 5, OK_REVIEW)
    pr = _pr(20, "task/10-x", [_commit(SHA_B)], [review], total=150)
    v = _one(_answer([_issue(10)], [pr]), _tasks((10, "x", SHA_B, "clean")))
    assert v.counted and v.reason.startswith("判定不了（review 的 head 不在")


# --- the vacancy line and the daily window (AC-2) -------------------------------------

BOARD = [
    _todo(30, blocked=[(29, "OPEN")]),
    _todo(
        31, body="依賴的任務／資料：PR #40（#41）合併後派。#42 也改同一檔，注意衝突。"
    ),
    _todo(32, title="[功能] 母單"),
    _todo(33, body="依賴的任務／資料：#42 也改同一檔，注意衝突。#43 合併後派。"),
]


def test_a_free_slot_with_a_task_to_dispatch_fails_on_the_last_line() -> None:
    issues = [_issue(n) for n in (10, 29, 41, 42)]
    lines, code = slots.report(
        _answer(issues, board=BOARD), _tasks((10, "x", SHA_A, "clean")), NOW
    )
    assert code == slots.VACANCY_EXIT == 11
    assert lines[0] == "名額：已用 1／3（算：#10 開發中）"
    assert lines[-1] == "名額空缺 2 個，請派工：#33"
    text = "\n".join(lines)
    assert "#30 有依賴，等 #29（blocked-by）" in text
    # #40 is closed (not an open number): only #41 holds #31; #42's sentence has no 後.
    assert "#31 有依賴，等 #41（本文）［V1.1］" in text
    assert "#32" not in text
    assert "#33 可派" in text


def test_the_daily_window_prints_the_vacancy_only() -> None:
    at = int(datetime(2026, 11, 15, 22, 0, tzinfo=TAIPEI).timestamp())
    lines, code = slots.report(
        _answer([_issue(10)], board=[_todo(33)]), _tasks((10, "x", SHA_A, "clean")), at
    )
    assert code == 0
    assert lines[-1].startswith("名額空缺 2 個，請派工：#33（台北 21:30～23:30 daily")


@pytest.mark.parametrize(
    ("hour", "minute", "inside"),
    [(21, 29, False), (21, 30, True), (23, 29, True), (23, 30, False)],
)
def test_the_daily_window_edges(hour: int, minute: int, inside: bool) -> None:
    at = int(datetime(2026, 11, 15, hour, minute, tzinfo=TAIPEI).timestamp())
    assert slots.in_daily(at) is inside


def test_no_free_slot_prints_no_board() -> None:
    tasks = _tasks(*((n, "x", SHA_A, "clean") for n in (10, 11, 12)))
    issues = [_issue(n) for n in (10, 11, 12)]
    lines, code = slots.report(_answer(issues, board=[_todo(33)]), tasks, NOW)
    assert code == 0
    assert lines[0].startswith("名額：已用 3／3")
    assert not any("待辦" in line for line in lines)


def test_a_free_slot_with_nothing_to_dispatch_does_not_fail() -> None:
    lines, code = slots.report(
        _answer([_issue(29)], board=[_todo(30, blocked=[(29, "OPEN")])]), {}, NOW
    )
    assert code == 0
    assert lines[-1] == "名額空缺 3 個，待辦沒有可派的單"


def test_the_query_reads_the_questions_and_the_slots_in_one_call() -> None:
    assert slots.QUERY.startswith("query OpenQuestions(")
    for part in ("headRefOid", "merged:pullRequests", "blockedBy", "POSITION", "body"):
        assert part in slots.QUERY
    assert slots.QUERY.isascii()


# --- AC-3: 2026-11-15 00:36 (台北) as GitHub holds it ------------------------------------


def test_the_2026_11_15_state_counts_two_of_three() -> None:
    """#702 waits for its backfill, #705 (PR #723) only for the merge, #711 (PR #724) has
    a must-fix, #722 started without a PR. The coordinator that took over counted 3／3."""
    at = int(datetime(2026, 11, 14, 16, 36, tzinfo=timezone.utc).timestamp())
    pr723 = _pr(
        723,
        "task/705-memory-upkeep",
        [
            _commit("df25a005e110778c873084e3951d1b97acfca4a3"),
            _commit("13e5fa019ab9b838e1b351c84815716b4b2ed162"),
        ],
        [
            # 6880602626, first line as posted.
            {
                "url": f"{REPO}/pull/723#issuecomment-6880602626",
                "createdAt": "2026-11-14T16:24:28Z",
                "body": "review：PR #723 獨立 review（統籌 `4a691b72`，非作者；head "
                "`13e5fa0`）可合併，必修 0 項；CI 綠後**由統籌合併，你不要自己合併**"
                f"\n\n- 合併後統籌照新流程結案\n\n{MARK}",
            },
            {
                "url": f"{REPO}/pull/723#issuecomment-6880631139",
                "createdAt": "2026-11-14T16:26:22Z",
                "body": "回報：收到 review 6880602626（可合併、必修 0 項）；不改 head `13e5fa01`",
            },
        ],
    )
    pr724 = _pr(
        724,
        "task/711-wake-tiers",
        [
            _commit("276400d4c4c98e39da8d04dd2466db6643a24fc9"),
            _commit("a72faa520a7faf828ed893f401bdfb83b3f7f22e"),
        ],
        [
            {
                "url": f"{REPO}/pull/724#issuecomment-6880734119",
                "createdAt": "2026-11-14T16:33:22Z",
                "body": "review：PR #724 獨立 review（統籌 `03713e80`，非作者；head "
                "`a72faa52`）必修 1 項；修完、CI 綠後**由統籌合併，你不要自己合併**"
                f"\n\n{MARK}",
            },
        ],
        ci=None,  # the required run still going
    )
    # #702 had no declaration then (the format is #727's); the batch-1 state of 00:36
    # as one, at the head its worktree had (b370713, 2026-11-14 21:53 台北).
    i702 = _issue(
        702,
        _comment(
            702,
            6881000001,
            "回報：等外部（head `b370713`）：批 1 回補（研究 DB，2023-06 起逐月），"
            "預計 2026-11-16 12:00（台北）",
        ),
    )
    tasks = _tasks(
        (
            702,
            "history-backfill-run",
            "b370713932f728042abab360f64cd279b5c5b23f",
            "clean",
        ),
        (705, "memory-upkeep", "13e5fa019ab9b838e1b351c84815716b4b2ed162", "clean"),
        (711, "wake-tiers", "a72faa520a7faf828ed893f401bdfb83b3f7f22e", "clean"),
        (722, "backfill-startup", "b89aa60" + "0" * 33, "dirty"),
    )
    answer = _answer(
        [i702, _issue(705), _issue(711), _issue(722), _issue(720)],
        [pr723, pr724],
        board=[
            _todo(720, title="[任務] 統籌 terminal 停在確認框時要被發現並通知使用者")
        ],
    )
    lines, code = slots.report(answer, tasks, at)
    assert lines[0] == (
        "名額：已用 2／3（算：#711 有必修 1 項、#722 開發中；"
        "不算：#702 等外部、#705 只等合併）"
    )
    assert f"{REPO}/pull/723#issuecomment-6880602626" in lines[2]
    assert lines[-1] == "名額空缺 1 個，請派工：#720"
    assert code == 11


# --- PR #737 review 6882741345 ----------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "waited"),
    [
        # #726 and #728 as they are on the board: #721 is named for reference, and
        # 「標示後的版本」 is no wait.
        ("#725（登記）合併後派；#721（規格改版）。", [725]),
        (
            "#681 的 `overnight_us`、今日名單頁的用詞（#729 拿掉研究狀態標示後的版本）；"
            "使用者要先建 bot 並寫好認證檔，第一則才送得出去。",
            [],
        ),
        (
            "PR #724（#711）合併後派。#713 也改 `docs/COORDINATOR.md`，注意衝突。",
            [724, 711],
        ),
        ("#702 批 1 驗收後再派; #690 結案後", [702, 690]),
        ("#700 完成之前不派", []),
    ],
)
def test_the_dependency_line_waits_only_for_a_merge_or_finish(line, waited) -> None:
    assert slots.waited_refs(line) == waited


def test_the_real_726_and_728_lines_leave_the_reference_open_issues_out() -> None:
    issues = [_issue(n) for n in (721, 725, 729)]
    board = [
        _todo(726, body="依賴的任務／資料：#725（登記）合併後派；#721（規格改版）。"),
        _todo(
            728,
            body="依賴的任務／資料：#681 的 `overnight_us`、今日名單頁的用詞"
            "（#729 拿掉研究狀態標示後的版本）；使用者要先建 bot。",
        ),
    ]
    lines, code = slots.report(_answer(issues, board=board), {}, NOW)
    text = "\n".join(lines)
    assert "#726 有依賴，等 #725（本文）［" in text
    assert "#728 可派" in text
    assert (lines[-1], code) == ("名額空缺 3 個，請派工：#728", 11)


@pytest.mark.parametrize(
    "line, waits",
    [
        # #927 on 2026-11-23 (#987): #925 is closed, the 公告 has not come.
        (
            "#925 合併；櫃買中心公告實施日（外部）。",
            ["外部（本文）：櫃買中心公告實施日（外部）"],
        ),
        ("#925 合併後派; 櫃買中心公告 (外部) ", ["外部（本文）：櫃買中心公告 (外部)"]),
        # The coordinator lifts it by rewriting the mark: no new syntax.
        (
            "#925 合併；櫃買中心公告實施日（已公告：https://www.tpex.org.tw/x）。",
            [],
        ),
        ("#925 合併後派。", []),
        (
            "公告" + "很長" * 60 + "（外部）",
            ["外部（本文）：公告" + ("很長" * 60)[:57] + "…"],
        ),
    ],
    ids=["927", "half-width", "lifted", "no-external", "cut"],
)
def test_an_external_event_in_the_dependency_line_waits(line, waits) -> None:
    item = _todo(927, body=f"依賴的任務／資料：{line}")["content"]
    # #925 is not open: only the external event waits.
    assert slots.dependencies(item, {10}) == waits
    # Open numbers not read: the external wait holds all the same.
    assert [w for w in slots.dependencies(item, None) if "#" not in w] == waits


def test_a_board_with_only_an_external_wait_claims_no_dispatchable_task() -> None:
    board = [
        _todo(927, body="依賴的任務／資料：#925 合併；櫃買中心公告實施日（外部）。")
    ]
    lines, code = slots.report(_answer(board=board), {}, NOW)
    assert (
        "  #927 有依賴，等 外部（本文）：櫃買中心公告實施日（外部）［V1.1］[任務] 下一張"
        in lines
    )
    assert (lines[-1], code) == ("名額空缺 3 個，待辦沒有可派的單", 0)
    # Next to a task that can go, only that one is named.
    board.append(_todo(928, body="依賴的任務／資料：#925 合併後派。"))
    lines, code = slots.report(_answer(board=board), {}, NOW)
    assert (lines[-1], code) == ("名額空缺 3 個，請派工：#928", 11)


def test_every_open_pr_of_the_task_must_only_wait_for_its_merge() -> None:
    ok = _pr(20, "task/10-x", [_commit(SHA_A)], [_review(20, 5, OK_REVIEW)])
    other = _pr(21, "task/10-y", [_commit(SHA_B)])
    tasks = _tasks((10, "x", SHA_A, "clean"), (10, "y", SHA_B, "clean"))
    v = _one(_answer([_issue(10)], [ok, other]), tasks)
    assert (v.counted, v.reason) == (True, "review 中（PR #21）")


def test_more_open_issues_than_read_keeps_the_reason_found() -> None:
    review = _review(20, 5, "review：PR #20（head `aaaaaaa`）必修 1 項")
    answer = _answer([], [_pr(20, "task/10-x", [_commit(SHA_A)], [review])])
    answer["data"]["repository"]["issues"]["totalCount"] = 150
    v = _one(answer, _tasks((10, "x", SHA_A, "clean")))
    assert v.counted
    assert v.reason.startswith("有必修 1 項（PR #20；")
    assert "判定不了（open Issue 超過 100 個" in v.reason


def test_a_partial_answer_claims_no_dispatchable_task() -> None:
    """gh exits 1 with data and errors (a project it cannot read): the tasks are judged
    from the data, no task is called dispatchable."""
    answer = _answer([_issue(10)], board=[_todo(33)])
    answer["data"]["user"] = {"projectV2": None}
    answer["errors"] = [{"type": "NOT_FOUND", "path": ["user", "projectV2"]}]
    lines, code = slots.report(answer, _tasks((10, "x", SHA_A, "clean")), NOW)
    assert lines[0] == "名額：已用 1／3（算：#10 開發中）"
    assert (
        lines[-1] == "名額空缺 2 個；待辦：未查完（GitHub 回部分錯誤：user.projectV2）"
    )
    assert code == 0


def test_the_query_holds_every_field_the_questions_read() -> None:
    """The thread fields come from coordinator_json, so a field unanswered_questions
    starts to read reaches the query patrol.sh sends."""
    import coordinator_json

    fields = coordinator_json.THREAD_FIELDS.format(n=coordinator_json.PAGE)
    assert coordinator_json.QUESTIONS_QUERY.count(fields) == 2
    assert slots.QUERY.count(fields) == 2
    # #1's body (#807), in either query patrol.sh may send.
    governance = coordinator_json.GOVERNANCE_FIELDS
    assert coordinator_json.QUESTIONS_QUERY.count(governance) == 1
    assert slots.QUERY.count(governance) == 1


def test_a_cancelled_duplicate_run_is_not_a_red_ci() -> None:
    """Found on the live run of 2026-11-14T19:15Z: PR #737's rollup said FAILURE because
    a run of the same head was cancelled by a newer one; its `required` was a success and
    the newer run was still going. The newest `required` decides."""
    review = _review(20, 5, OK_REVIEW)
    runs = [
        ("suite", "CANCELLED", "2026-11-14T19:03:05Z"),
        ("required", "SUCCESS", "2026-11-14T19:03:08Z"),
        ("backend", None, "2026-11-14T19:03:34Z"),
    ]
    pr = _pr(20, "task/10-x", [_commit(SHA_A)], [review], runs=runs)
    assert pr["tip"]["nodes"][0]["commit"]["statusCheckRollup"]["state"] == "FAILURE"
    assert not _one(
        _answer([_issue(10)], [pr]), _tasks((10, "x", SHA_A, "clean"))
    ).counted
    runs.append(("required", "FAILURE", "2026-11-14T19:20:00Z"))
    pr = _pr(20, "task/10-x", [_commit(SHA_A)], [review], runs=runs)
    v = _one(_answer([_issue(10)], [pr]), _tasks((10, "x", SHA_A, "clean")))
    assert (v.counted, v.reason) == (True, "CI 紅（PR #20）")


# --- #1582: research tickets below 2 with a slot free and nothing to dispatch ---------

# 台北 2026-12-13 21:20 was in the daily window; 08:00 the next morning is not.
MORNING = int(datetime(2026, 12, 14, 8, 0, tzinfo=TAIPEI).timestamp())
NOTHING = [_todo(30, blocked=[(29, "OPEN")])]


def _research(n: int | None, board=NOTHING) -> dict:
    """The answer with N open research-loop Issues (QUERY's research alias), or none read."""
    answer = _answer([_issue(29)], board=board, research=n)
    if n is None:
        del answer["data"]["repository"]["research"]
    return answer


@pytest.mark.parametrize("n", [0, 1])
def test_research_below_two_with_nothing_to_dispatch_exits_13(n: int) -> None:
    lines, code = slots.report(_research(n), {}, MORNING)
    assert code == slots.RESEARCH_EXIT == 13
    assert lines[-1] == (
        f"研究單 {n}／2 張，名額空 3 個，待辦沒有可派的單：照 research-loop 開研究單"
    )


def test_two_research_tickets_print_no_research_line() -> None:
    lines, code = slots.report(_research(2), {}, MORNING)
    assert code == 0
    assert lines[-1] == "名額空缺 3 個，待辦沒有可派的單"
    assert not any(line.startswith("研究單") for line in lines)


def test_the_daily_window_prints_no_research_line() -> None:
    at = int(datetime(2026, 12, 13, 21, 30, tzinfo=TAIPEI).timestamp())
    lines, code = slots.report(_research(0), {}, at)
    assert code == 0
    assert lines[-1] == "名額空缺 3 個，待辦沒有可派的單"


def test_a_task_to_dispatch_keeps_exit_11_whatever_the_research_count() -> None:
    lines, code = slots.report(_research(0, board=[_todo(33)]), {}, MORNING)
    assert code == slots.VACANCY_EXIT == 11
    assert lines[-1] == "名額空缺 3 個，請派工：#33"


def test_research_count_not_read_is_not_zero() -> None:
    lines, code = slots.report(_research(None), {}, MORNING)
    assert code == 0
    assert (
        lines[-1]
        == "名額空缺 3 個，待辦沒有可派的單；研究單：未查完（沒讀到 research-loop 的張數）"
    )


def test_no_free_slot_prints_no_research_line() -> None:
    tasks = _tasks(*((n, "x", SHA_A, "clean") for n in (10, 11, 12)))
    answer = _research(0)
    answer["data"]["repository"]["issues"]["nodes"] += [_issue(n) for n in (10, 11, 12)]
    answer["data"]["repository"]["issues"]["totalCount"] = 4
    lines, code = slots.report(answer, tasks, MORNING)
    assert code == 0
    assert not any(line.startswith("研究單") for line in lines)


def test_the_query_counts_the_open_research_tickets_in_the_same_call() -> None:
    assert 'research:issues(states:OPEN,labels:["research-loop"]' in slots.QUERY
    assert slots.QUERY.isascii()


# --- the verdict's fields (PR #1590 review 7685559250) --------------------------------


def _fields(answer, now=MORNING, tasks=None) -> dict:
    fields: dict = {}
    slots.report(answer, tasks or {}, now, None, fields)
    return fields


@pytest.mark.parametrize(("board", "slots_exit"), [(NOTHING, 13), ([_todo(33)], 11)])
def test_the_daily_window_holds_11_and_13_in_the_verdict(board, slots_exit) -> None:
    at = int(datetime(2026, 12, 13, 22, 0, tzinfo=TAIPEI).timestamp())
    fields = _fields(_research(0, board=board), at)
    assert (fields["slots_exit"], fields["held"]) == (slots_exit, "daily")


def test_outside_the_daily_window_nothing_is_held() -> None:
    fields = _fields(_research(0))
    assert (fields["slots_exit"], fields["held"]) == (13, None)


def test_the_research_count_not_read_judges_nothing() -> None:
    assert _fields(_research(None)) == {}
    assert _fields(None) == {}


def _write(tmp_path, exit_code: int, fields: dict | None, now=MORNING) -> dict:
    path = tmp_path / "fields.json"
    path.write_text(json.dumps(fields) if fields else "", "utf-8")
    slots.write_verdict(str(tmp_path), now, exit_code, str(path))
    return json.loads((tmp_path / slots.VERDICT).read_text("utf-8"))


def test_a_patrol_that_could_not_judge_keeps_the_last_verdict(tmp_path) -> None:
    judged = {
        "slots_exit": 13,
        "held": None,
        "free": 2,
        "research_open": 0,
        "dispatchable": [],
    }
    first = _write(tmp_path, 13, judged)
    later = _write(tmp_path, 0, None, MORNING + 2400)
    assert {k: later[k] for k in slots.JUDGED} == {k: first[k] for k in slots.JUDGED}
    assert later["unread_at"] == "2026-12-14T00:40:00Z" and later["unread_exit"] == 0
    stopped = _write(tmp_path, 0, {**judged, "slots_exit": 0}, MORNING + 3600)
    assert stopped["slots_exit"] == 0 and "unread_at" not in stopped


def test_no_verdict_yet_and_not_read_has_no_judged_time(tmp_path) -> None:
    doc = _write(tmp_path, 0, None)
    assert doc["at"] is None and doc["slots_exit"] is None


# --- "nothing to open" recorded and judged (#1892) ------------------------------------

NO_TOPIC_URL = _url(slots.RESEARCH_LIST_ISSUE, 900)


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=repo,
        check=True,
        capture_output=True,
    )


def _push(repo: Path, message: str) -> None:
    """A commit, and origin/master at it."""
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)
    _git(repo, "update-ref", "refs/remotes/origin/master", "HEAD")


@pytest.fixture
def research_repo(tmp_path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    for path in slots.NO_TOPIC_INPUTS:
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(f"{path}\n", "utf-8")
    _push(repo, "one")
    return repo


@pytest.fixture
def searched(tmp_path, research_repo) -> tuple[str, str]:
    """(LOGS, REPO) with a comment written and recorded at MORNING."""
    logs = tmp_path / "logs"
    logs.mkdir()
    comment = {"created_at": slots._iso(MORNING)}
    args = (str(logs), MORNING, str(research_repo), NO_TOPIC_URL, comment)
    assert slots.record_no_topic(*args) == ""
    return str(logs), str(research_repo)


def _list(edited: str | None) -> dict:
    """QUERY's answer: the research list's body last edited at EDITED."""
    return {"data": {"repository": {"researchList": {"lastEditedAt": edited}}}}


def _state(logs: str, now: int, repo: str, answer=_list(None)) -> dict:
    return slots.no_topic_state(logs, now, repo, answer)


@pytest.mark.parametrize(("after", "valid"), [(-60, True), (0, True), (1, False)])
def test_the_list_edited_after_the_comment_ends_it(searched, after, valid) -> None:
    logs, repo = searched
    edited = slots._iso(MORNING + after)
    state = _state(logs, MORNING + 60, repo, _list(edited))
    assert (state["valid"], state["list_edited_at"]) == (valid, edited)


@pytest.mark.parametrize("answer", [None, {}, {"data": {"repository": {}}}])
@pytest.mark.parametrize(("after", "valid"), [(-60, True), (60, False)])
def test_the_list_not_read_keeps_what_was_read(searched, answer, after, valid) -> None:
    """GitHub not read: as the last verdict had it, neither valid nor ended by itself."""
    logs, repo = searched
    assert _state(logs, MORNING, repo, answer)["valid"] is False  # never read yet
    state = _state(logs, MORNING, repo, _list(slots._iso(MORNING + after)))
    for _ in range(2):  # kept through more than one patrol
        slots.write_verdict(logs, MORNING, 0, "", False, state)
        state = _state(logs, MORNING + 120, repo, answer)
        assert state["valid"] is valid


def test_the_query_reads_when_the_list_was_edited() -> None:
    assert "researchList:issue(number:1314){lastEditedAt}" in slots.QUERY


def test_a_recorded_search_holds_while_nothing_changed(searched) -> None:
    logs, repo = searched
    assert _state(logs, MORNING, repo) == {
        "valid": True,
        "url": NO_TOPIC_URL,
        "reason": None,
        "list_edited_at": None,
    }
    (Path(repo) / "README.md").write_text("another file", "utf-8")
    _push(Path(repo), "not an input")
    assert _state(logs, MORNING + 60, repo)["valid"] is True


@pytest.mark.parametrize("path", slots.NO_TOPIC_INPUTS)
def test_any_research_input_changed_ends_it(searched, path: str) -> None:
    logs, repo = searched
    (Path(repo) / path).write_text("changed", "utf-8")
    # In the working tree only, not on origin/master yet: still valid.
    assert _state(logs, MORNING, repo)["valid"] is True
    _push(Path(repo), "two")
    state = _state(logs, MORNING, repo)
    assert state["valid"] is False and state["reason"].endswith(path)


def test_seven_days_after_the_comment_it_ends(searched) -> None:
    logs, repo = searched
    week = 7 * 86400
    assert _state(logs, MORNING + week - 1, repo)["valid"] is True
    state = _state(logs, MORNING + week, repo)
    assert (state["valid"], state["reason"]) == (False, "已滿 7 天")


def test_recording_an_old_comment_again_extends_nothing(searched) -> None:
    logs, repo = searched
    later = MORNING + 6 * 86400
    comment = {"created_at": slots._iso(MORNING)}
    assert slots.record_no_topic(logs, later, repo, NO_TOPIC_URL, comment) == ""
    assert _state(logs, later, repo)["valid"] is True
    assert _state(logs, later + 86400, repo)["valid"] is False


@pytest.mark.parametrize("text", [None, "", '{"url": "https', "not json", "[]", "{}"])
def test_a_record_that_cannot_be_read_is_not_valid(searched, text) -> None:
    logs, repo = searched
    path = Path(logs) / slots.NO_TOPIC
    path.unlink() if text is None else path.write_text(text, "utf-8")
    assert _state(logs, MORNING, repo)["valid"] is False


def test_git_that_cannot_read_an_input_is_not_valid(searched, tmp_path) -> None:
    logs, repo = searched
    empty = tmp_path / "empty"
    empty.mkdir()
    assert _state(logs, MORNING, str(empty))["valid"] is False
    (Path(repo) / slots.NO_TOPIC_INPUTS[0]).unlink()
    _push(Path(repo), "an input is gone")
    assert _state(logs, MORNING, repo)["valid"] is False


def test_the_verdict_has_the_state_judged_this_time(tmp_path) -> None:
    """Also when the slots were not judged; not given is not valid."""
    state = {"valid": True, "url": NO_TOPIC_URL, "reason": None}
    slots.write_verdict(str(tmp_path), MORNING, 0, "", False, state)
    path = tmp_path / slots.VERDICT
    assert json.loads(path.read_text("utf-8"))["no_topic"] == state
    slots.write_verdict(str(tmp_path), MORNING, 0, "")
    assert json.loads(path.read_text("utf-8"))["no_topic"]["valid"] is False
