"""tools/ops/close_task.sh: what it refuses, what it deletes and in which order (#282).

Moved out of test_coordinator_scripts.py unchanged (#1758), so CI can run them in another
backend shard (tools/ci/suite_split.py). The harness, its fakes and the fixture close stay
there: the scripts run from a copy in a sandbox repository and reach nothing real.
"""

# The fixtures (close, evidence, h)
# come from test_coordinator_scripts; pytest hands them over by parameter name, which ruff
# reads as a redefinition.
# ruff: noqa: F811

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_coordinator_scripts import (  # noqa: F401  (the fixtures)
    BASH,
    DELETING,
    INTEGRATION,
    INTEGRATION_RUNS,
    MERGE_SHA,
    OPS,
    PRECEDENTS,
    REPO_ID,
    ROOT,
    SHA,
    Harness,
    _assert_nothing_deleted,
    _docker_steps,
    _git_subcommands,
    _guard,
    _integration_green,
    _issue_closes,
    _json_line,
    _link,
    _merged_into,
    _ok,
    _promise,
    _promise_kept,
    close,
    evidence,
    h,
)

pytestmark = pytest.mark.skipif(BASH is None, reason="bash is required")


def test_close_task_removes_everything_and_unlinks_junctions_first(
    close: Harness,
) -> None:
    result = close.close_task(close.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    assert line["pr"] == 290 and line["merge_commit"] == MERGE_SHA
    assert line["board"] == "完成"
    orca = close.calls("orca")
    closed = [c for c in orca if c.startswith("terminal close")]
    assert closed == [
        f"terminal close --terminal {t} --tab --json"
        for t in ("term_agent", "term_shell")
    ]
    rm = next(i for i, c in enumerate(orca) if c.startswith("worktree rm"))
    assert all(orca.index(c) < rm for c in closed)
    assert f"--worktree {REPO_ID}::{close.wt.as_posix()} --force" in orca[rm]
    assert not close.wt.exists() and not close.extra.exists()
    assert "task/282-dryrun" not in close.branches()
    # The junction (symlink on Linux) was unlinked on its own before the tree went, and
    # what it pointed to is untouched.
    steps = line["steps"]
    unlinked = [i for i, s in enumerate(steps) if s.endswith("/deps/node_modules")]
    assert len(unlinked) == 1 and steps[unlinked[0]].startswith("unlinked:")
    assert unlinked[0] < steps.index(f"extra_removed:{close.extra.as_posix()}")
    assert (close.target / "keep.txt").read_text(encoding="utf-8") == "keep"
    assert any("worktree prune" in c for c in close.calls("git"))
    assert any("updateProjectV2" in c and "o=OPT-DONE" in c for c in close.calls("gh"))


def test_close_task_needs_slug_when_the_issue_has_two_worktrees(close: Harness) -> None:
    second = close.root / "wt" / "task-282-coordinator-scripts"
    second.mkdir(parents=True)
    listing = json.loads((close.fake / "orca_worktree_list.json").read_text("utf-8"))
    listing["result"]["worktrees"].append(
        {
            "path": second.as_posix(),
            "branch": "refs/heads/task/282-coordinator-scripts",
            "id": f"{REPO_ID}::{second.as_posix()}",
        }
    )
    close.answer("orca_worktree_list", listing)
    result = close.close_task(close.extra)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "--slug" in result.stderr
    _assert_nothing_deleted(close)

    args = ("--slug", "dryrun", "--no-board", "--extra-dir", close.extra.as_posix())
    result = close.run("close_task.sh", "282", *args)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _json_line(result)["board"] == "skipped"
    assert not close.wt.exists() and second.is_dir()
    assert not [c for c in close.calls("gh") if "updateProjectV2" in c]


# --- #1219: the worktree dispatch.sh named, whatever branch it is on --------------------


def _wt_on(h: Harness, branch: str | None, *, extra_path: Path | None = None) -> None:
    """The orca listing with the task's worktree (task-282-dryrun) on BRANCH (None:
    detached); with EXTRA_PATH, that worktree stays on task/282-dryrun and EXTRA_PATH is
    a second task-282-* worktree on BRANCH."""
    listing = json.loads((h.fake / "orca_worktree_list.json").read_text("utf-8"))
    rows = listing["result"]["worktrees"]
    row = rows[0]
    if extra_path is not None:
        extra_path.mkdir(parents=True)
        row = {
            "path": extra_path.as_posix(),
            "id": f"{REPO_ID}::{extra_path.as_posix()}",
        }
        rows.append(row)
    row.pop("branch", None)
    if branch is not None:
        row["branch"] = f"refs/heads/{branch}"
    h.answer("orca_worktree_list", listing)


def test_close_task_takes_the_dispatch_worktree_on_another_branch(
    close: Harness,
) -> None:
    """AC-1 (#1219): the worktree task-282-dryrun was switched to docs/282-y for a second
    PR; it is still the task's, so it goes with its terminals and docs/282-y."""
    _wt_on(close, "docs/282-y")
    close.write("branches.txt", "master\ntask/282-dryrun\ndocs/282-y\n")
    result = close.close_task(close.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    assert line["worktree"] == close.wt.as_posix()
    assert line["branch"] == "task/282-dryrun" and line["board"] == "完成"
    orca = close.calls("orca")
    assert [c.split()[3] for c in orca if c.startswith("terminal close")] == [
        "term_agent",
        "term_shell",
    ]
    assert any(c.startswith("worktree rm") for c in orca)
    assert not close.wt.exists()
    assert "task/282-dryrun" not in close.branches()
    assert "docs/282-y" not in close.branches()
    steps = line["steps"]
    assert "branch_deleted" in steps and "worktree_branch_deleted:docs/282-y" in steps
    assert "merge-base --is-ancestor refs/heads/docs/282-y origin/master" in (
        _git_subcommands(close)
    )


@pytest.mark.parametrize("state", ["branch-unmerged", "detached-unmerged"])
def test_close_task_deletes_nothing_when_the_worktrees_other_head_is_not_merged(
    close: Harness, state: str
) -> None:
    """AC-1 (#1219): the dispatch worktree on another branch (or detached) whose HEAD is
    not in origin/master: refused, nothing deleted."""
    if state == "branch-unmerged":
        _wt_on(close, "docs/282-y")
        close.write("git_ancestor_exit_docs_282-y", "1")
    else:
        _wt_on(close, None)
        close.write("worktree_head.txt", "d" * 40 + "\n")
        close.write("git_ancestor_exit_" + "d" * 40, "1")
    close.write("branches.txt", "master\ntask/282-dryrun\ndocs/282-y\n")
    result = close.close_task(close.extra)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "未刪除任何東西" in result.stderr and "origin/master" in result.stderr
    _assert_nothing_deleted(close)
    assert "docs/282-y" in close.branches()


@pytest.mark.parametrize(
    "slug, branch",
    [
        ("dryrun", "docs/282-y"),
        ("dryrun", None),
        (None, "docs/282-y"),
    ],
    ids=["slug-other-branch", "slug-detached", "no-slug-two-worktrees"],
)
def test_close_task_refuses_a_task_worktree_it_did_not_choose(
    close: Harness, slug: str | None, branch: str | None
) -> None:
    """AC-1 (#1219): a task-282-* worktree that is not the one to delete would stay with
    its terminals while the board says 完成: refused, nothing deleted, no board."""
    other = close.root / "wt" / "task-282-x"
    _wt_on(close, branch, extra_path=other)
    args = ["282", "--extra-dir", close.extra.as_posix()]
    if slug:
        args += ["--slug", slug]
    result = close.run("close_task.sh", *args)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "未刪除任何東西" in result.stderr
    assert other.as_posix() in result.stderr
    if slug:
        assert "沒有被選為要刪的" in result.stderr
        assert ("docs/282-y" if branch else "detached") in result.stderr
    else:
        assert "--slug" in result.stderr
    _assert_nothing_deleted(close)
    assert other.is_dir() and _json_line(result)["board"] == ""


def test_close_task_deletes_the_issues_other_merged_task_branches(
    close: Harness,
) -> None:
    """AC-1 (#1219, decision 7380941588): after task/282-dryrun's PR, task/282-a (merged,
    no worktree) goes; task/282-b (not in origin/master) and task/282-w (a worktree has
    it) stay, listed with the reason; the close is not stopped."""
    close.write(
        "branches.txt",
        "master\ntask/282-dryrun\ntask/282-a\ntask/282-b\ntask/282-w\n",
    )
    close.write("git_ancestor_exit_task_282-b", "1")
    trees = (close.fake / "git_worktrees.txt").read_text("utf-8")
    close.write(
        "git_worktrees.txt",
        trees + f"worktree {(close.root / 'elsewhere').as_posix()}\nHEAD {SHA}\n"
        "branch refs/heads/task/282-w\n\n",
    )
    result = close.close_task(close.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    assert line["board"] == "完成"
    assert close.branches() == ["master", "task/282-b", "task/282-w"]
    steps = line["steps"]
    assert "other_branch_deleted:task/282-a" in steps
    assert "other_branch_kept:task/282-b:不在 origin/master" in steps
    assert "other_branch_kept:task/282-w:worktree 在用" in steps
    assert steps.index("branch_deleted") < steps.index(
        "other_branch_deleted:task/282-a"
    )


@pytest.mark.parametrize(
    "pr_list",
    [
        [],
        [{"number": 290, "state": "OPEN", "mergeCommit": None, "headRefName": "x"}],
        [{"number": 290, "state": "CLOSED", "mergeCommit": None, "headRefName": "x"}],
        # A merge commit alone is not proof: only state MERGED is.
        [
            {
                "number": 290,
                "state": "OPEN",
                "mergeCommit": {"oid": MERGE_SHA},
                "headRefName": "x",
            }
        ],
    ],
    ids=["no-pr", "open", "closed-unmerged", "open-with-merge-commit"],
)
def test_close_task_deletes_nothing_when_the_pr_is_not_merged(
    close: Harness, pr_list: list
) -> None:
    close.answer("gh_pr_list", pr_list)
    result = close.close_task(close.extra)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "未刪除任何東西" in result.stderr
    _assert_nothing_deleted(close)


@pytest.mark.parametrize(
    "runs",
    [
        [],
        [{"headSha": MERGE_SHA, "status": "in_progress", "conclusion": ""}],
        [{"headSha": MERGE_SHA, "status": "completed", "conclusion": "failure"}],
        [
            {"headSha": "c" * 40, "status": "completed", "conclusion": "failure"},
            {"headSha": MERGE_SHA, "status": "completed", "conclusion": "success"},
        ],
    ],
    ids=["no-run", "pending", "failure", "newer-master-run-red"],
)
def test_close_task_deletes_nothing_when_master_ci_is_not_green(
    close: Harness, runs: list
) -> None:
    close.answer("gh_run_list", runs)
    result = close.close_task(close.extra)
    assert result.returncode == 1, result.stdout + result.stderr
    _assert_nothing_deleted(close)


@pytest.mark.parametrize("case", list(PRECEDENTS))
def test_close_task_on_the_precedents(close: Harness, case: str) -> None:
    """AC-1, AC-3 (#1275): #1043 and #1147 as their PRs closed them (here as #282, the
    commitments moved with it) are refused with the AC no commitment names; ticked by
    hand they close. #1675 AC-1: #1487 and #1607, their AC held by a range, close."""
    number, body, records, left = PRECEDENTS[case]
    _ac_body(close, body)
    with (close.data / "logs" / "commitments.jsonl").open("a", encoding="utf-8") as out:
        for record in records:
            if record["type"] == "add":
                record = {
                    **record,
                    "issue": 282,
                    "text": record["text"].replace(f"#{number}", "#282"),
                    "url": record["url"].replace(f"/issues/{number}#", "/issues/282#"),
                }
            out.write(json.dumps(record, ensure_ascii=False) + "\n")
    result = close.close_task(close.extra)
    if left:
        error = _ac_refused(close, result)
        names = "、".join(f"AC-{n}" for n in left)
        assert f"#282 的 {names} 沒勾" in error
    else:
        assert result.returncode == 0, result.stdout + result.stderr
        assert not close.wt.exists()


AC_BODY = (
    "## 驗收條件\n\n"
    "- [x] AC-1：做完的。\n"
    "- [ ] AC-2：留到合併後的。\n"
    "  - [ ] AC-3：縮排的也算。\n"
    "- [X] AC-4：大寫 X 也是勾了。\n"
    "- [ ] ~~AC-5：照決定移走的。~~\n"
)


def _ac_body(h: Harness, body: str) -> None:
    h.answer("gh_issue_body", {"body": body})


def _ac_refused(h: Harness, result: subprocess.CompletedProcess, rc: int = 5) -> str:
    assert result.returncode == rc, result.stdout + result.stderr
    error = _json_line(result)["error"]
    assert "未刪除任何東西" in error
    _assert_nothing_deleted(h)
    assert not [c for c in h.calls("gh") if c.startswith("run list")]
    return error


def test_close_task_refuses_an_ac_not_ticked_without_a_commitment(
    close: Harness,
) -> None:
    """AC-1 (#1275): AC-2 and AC-3 are not ticked and nothing promises them: exit 5, the
    two named with both ways out, and nothing deleted, the board untouched."""
    _ac_body(close, AC_BODY)
    _promise(close, "c1", 282, "#282 AC-1：已勾的那條也有承諾，不影響")
    error = _ac_refused(close, close.close_task(close.extra))
    assert "#282 的 AC-2、AC-3 沒勾" in error
    # PR #1279 review 2: where the commitment goes and how it names each AC.
    assert "照 PR #290 的證據在 #282 本文勾掉" in error
    assert "在 #282（不是 PR 頁）留統籌承諾" in error
    assert "（逐條或寫範圍「AC-1～3」）" in error and "commit.sh add" in error
    assert "AC-5" not in error and "AC-4" not in error
    # The body was read once, the commitments file not written.
    assert [c for c in close.calls("gh") if c.startswith("issue view")] == [
        "issue view 282 --repo YiCheng0608/stock-lab --json body"
    ]


def test_close_task_goes_on_when_each_ac_left_has_a_commitment(close: Harness) -> None:
    """AC-1: a commitment not kept yet naming each AC not ticked (one of them through its
    link only) lets the close go on; one without a time counts as well."""
    _ac_body(close, AC_BODY)
    _promise(close, "c1", 282, "#282 AC-2：12/07 讀回")
    with (close.data / "logs" / "commitments.jsonl").open("a", encoding="utf-8") as out:
        record = {
            "type": "add",
            "id": "c2",
            "due": "2026-12-07T01:00:00Z",
            "text": "AC-3 部署後讀回",
            "url": "https://github.com/YiCheng0608/stock-lab/issues/282#issuecomment-9",
            "at": "2026-11-20T00:00:00Z",
        }
        out.write(json.dumps(record, ensure_ascii=False) + "\n")
    before = (close.data / "logs" / "commitments.jsonl").read_bytes()
    result = close.close_task(close.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _json_line(result)["board"] == "完成"
    assert not close.wt.exists()
    assert (close.data / "logs" / "commitments.jsonl").read_bytes() == before


@pytest.mark.parametrize("how", ["kept", "ac-10-only-ac-1", "other-issue", "other-ac"])
def test_close_task_refuses_a_commitment_that_does_not_cover_the_ac(
    close: Harness, how: str
) -> None:
    """AC-1: a commitment already kept, one naming AC-1 when AC-10 is open, one of another
    Issue (its text naming this one's AC), and one naming another AC do not count."""
    if how == "ac-10-only-ac-1":
        _ac_body(close, "- [x] AC-1：做完。\n- [ ] AC-10：留著。\n")
        _promise(close, "c1", 282, "#282 AC-1：讀回")
        want = "AC-10"
    else:
        _ac_body(close, "- [ ] AC-2：留著。\n")
        want = "AC-2"
        if how == "kept":
            _promise(close, "c1", 282, "#282 AC-2：讀回")
            _promise_kept(close, "c1")
        elif how == "other-issue":
            _promise(close, "c1", 283, "#282 AC-2：寫錯 Issue 的承諾")
        else:
            _promise(close, "c1", 282, "#282 AC-20：別條")
    error = _ac_refused(close, close.close_task(close.extra))
    assert f"#282 的 {want} 沒勾" in error


@pytest.mark.parametrize(
    "body",
    [
        "- [x] AC-1：做完。\n- [X] AC-2：做完。\n- [ ] ~~AC-3：照決定取消。~~\n",
        "沒有 AC 行的 Issue（研究單）。\n- [ ] 一般待辦\n",
    ],
    ids=["ticked-and-struck", "no-ac-lines"],
)
def test_close_task_takes_ticked_struck_and_no_ac_lines(
    close: Harness, body: str
) -> None:
    """AC-1: `- [X]`, a struck AC and an Issue with no AC line pass, without the
    commitments file (it is not there)."""
    _ac_body(close, body)
    assert not (close.data / "logs" / "commitments.jsonl").exists()
    result = close.close_task(close.extra)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    "how", ["no-file", "no-logs", "bad-line", "no-body", "no-script"]
)
def test_close_task_refuses_when_the_ac_check_cannot_be_read(
    close: Harness, how: str
) -> None:
    """AC-1: an AC not ticked with no commitments file, no logs/ directory or a line of it
    that cannot be read, or a body gh cannot read: no pass, nothing deleted."""
    _ac_body(close, AC_BODY)
    env = {}
    if how == "no-file":
        want = "AC-2、AC-3 沒勾"
    elif how == "no-logs":
        env["STOCK_DATA_DIR"] = (close.root / "no-such-data").as_posix()
        want = "承諾檔讀不到，AC 沒有核對：沒有 logs/ 目錄"
    elif how == "bad-line":
        _promise(close, "c1", 282, "#282 AC-2、AC-3：讀回")
        with (close.data / "logs" / "commitments.jsonl").open("a") as out:
            out.write("{not json\n")
        want = "承諾檔讀不到，AC 沒有核對："
    elif how == "no-body":
        close.write("gh_issue_body_fails", "")
        want = "讀不到 #282 的本文（AC 沒有核對）"
    else:
        # Review suggestion 2: Python's own exit 2 is not taken for the file's.
        (close.ops / "commitments.py").unlink()
        want = f"找不到 {close.ops.as_posix()}/commitments.py，AC 沒有核對"
    rc = 5 if how == "no-file" else 1
    error = _ac_refused(close, close.close_task(close.extra, **env), rc)
    assert want in error
    if how == "bad-line":
        assert "第 2 列讀不懂" in error


# The branch's 20 newest runs, all green and none of them the merge commit's (#542).
NEWER_RUNS = [
    {"headSha": f"{i:040x}", "status": "completed", "conclusion": "success"}
    for i in range(1, 21)
]


def _commit_lookups(h: Harness) -> list[str]:
    return [c for c in h.calls("gh") if c.startswith("run list") and "--commit" in c]


def test_close_task_looks_up_a_merge_commit_older_than_the_newest_runs(
    close: Harness,
) -> None:
    """AC-1 (#542): an Issue reopened for an AC after the merge (#461) can be closed."""
    close.answer("gh_run_list", NEWER_RUNS)
    # Two runs of the merge commit listed lowest id first: the latest one (highest
    # databaseId) decides, not the first listed (#314).
    close.answer(
        "gh_run_list_commit",
        [
            {
                "databaseId": 3,
                "headSha": MERGE_SHA,
                "status": "completed",
                "conclusion": "cancelled",
            },
            {
                "databaseId": 7,
                "headSha": MERGE_SHA,
                "status": "completed",
                "conclusion": "success",
            },
        ],
    )
    result = close.close_task(close.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not close.wt.exists() and not close.extra.exists()
    [lookup] = _commit_lookups(close)
    assert f"--branch master --event push --workflow CI --commit {MERGE_SHA}" in lookup
    assert _run_branches(close) == ["master", "master"]


@pytest.mark.parametrize(
    "commit_runs, error",
    [
        ([], "merge commit bbbbbbbbb 的 CI 是 missing"),
        (
            [
                {
                    "databaseId": 4,
                    "headSha": MERGE_SHA,
                    "status": "completed",
                    "conclusion": "success",
                },
                {
                    "databaseId": 9,
                    "headSha": MERGE_SHA,
                    "status": "completed",
                    "conclusion": "failure",
                },
            ],
            "merge commit bbbbbbbbb 的 CI 是 failure",
        ),
        (
            [
                {
                    "databaseId": 9,
                    "headSha": "c" * 40,
                    "status": "completed",
                    "conclusion": "success",
                }
            ],
            "merge commit bbbbbbbbb 的 CI 是 missing",
        ),
        (None, "gh run list --commit 失敗"),
    ],
    ids=["no-run", "latest-red", "other-commit", "gh-fails"],
)
def test_close_task_deletes_nothing_when_an_older_merge_commit_is_not_green(
    close: Harness, commit_runs: list | None, error: str
) -> None:
    """AC-2 (#542): the lookup by commit refuses as the branch list does."""
    close.answer("gh_run_list", NEWER_RUNS)
    if commit_runs is None:
        close.write("gh_run_list_commit_fails", "")
    else:
        close.answer("gh_run_list_commit", commit_runs)
    result = close.close_task(close.extra)
    assert result.returncode == 1, result.stdout + result.stderr
    assert error in result.stderr
    _assert_nothing_deleted(close)


def test_close_task_does_not_look_up_a_merge_commit_the_newest_runs_list(
    close: Harness,
) -> None:
    close.answer(
        "gh_run_list",
        NEWER_RUNS
        + [{"headSha": MERGE_SHA, "status": "completed", "conclusion": "success"}],
    )
    result = close.close_task(close.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not _commit_lookups(close)


def _run_branches(h: Harness) -> list[str]:
    """The --branch of every gh run list call."""
    return [
        c.split("--branch ", 1)[1].split()[0]
        for c in h.calls("gh")
        if c.startswith("run list")
    ]


def test_close_task_checks_ci_on_the_branch_the_pr_merged_into(close: Harness) -> None:
    """AC-2 (#332): a PR into an integration branch is judged by its CI and history."""
    _merged_into(close, INTEGRATION)
    # master has no run of the merge commit and its newest run is red: only INTEGRATION's
    # runs may decide.
    close.answer(
        "gh_run_list",
        [{"headSha": "c" * 40, "status": "completed", "conclusion": "failure"}],
    )
    close.answer(
        INTEGRATION_RUNS,
        [{"headSha": MERGE_SHA, "status": "completed", "conclusion": "success"}],
    )
    result = close.close_task(close.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    assert line["base"] == INTEGRATION and line["merge_commit"] == MERGE_SHA
    assert _run_branches(close) == [INTEGRATION]
    git = _git_subcommands(close)
    assert f"fetch --quiet origin {INTEGRATION}" in git
    assert (
        f"merge-base --is-ancestor refs/heads/task/282-dryrun origin/{INTEGRATION}"
        in git
    )
    assert not [
        c for c in git if c.startswith(("fetch", "merge-base")) and "master" in c
    ]
    assert not close.wt.exists() and not close.extra.exists()
    # AC-5: GitHub does not act on Closes #282 in a PR into a branch other than master.
    assert line["issue_close"] == "closed"
    assert _issue_closes(close) == [
        "issue close 282 --repo YiCheng0608/stock-lab --comment PR #290 已合併進 "
        f"{INTEGRATION}，merge commit bbbbbbbbb 的 CI 綠（close_task.sh）"
    ]


def test_close_task_checks_master_ci_for_a_pr_into_master(close: Harness) -> None:
    result = close.close_task(close.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    assert line["base"] == "master" and line["issue_close"] == "not_needed"
    assert _run_branches(close) == ["master"]
    git = _git_subcommands(close)
    assert "fetch --quiet origin master" in git
    assert "merge-base --is-ancestor refs/heads/task/282-dryrun origin/master" in git
    # AC-5: merging into master closed the Issue already.
    assert not _issue_closes(close)


@pytest.mark.parametrize(
    "why", ["dirty-worktree", "busy-terminal", "protected-extra-dir"]
)
def test_close_task_leaves_the_issue_open_when_a_later_check_fails(
    close: Harness, why: str
) -> None:
    """AC-5 (#332): the integration branch's CI is green, yet a later check refuses."""
    _integration_green(close)
    dirs = [close.extra]
    if why == "dirty-worktree":
        close.write("git_status.txt", " M file.txt\n")
    elif why == "busy-terminal":
        close.answer("orca_terminal_wait", _ok({"wait": {"satisfied": False}}))
    else:
        dirs = [close.data]
    result = close.close_task(*dirs)
    assert result.returncode == 1, result.stdout + result.stderr
    assert _json_line(result)["issue_close"] == ""
    _assert_nothing_deleted(close)


def test_close_task_deletes_nothing_when_the_issue_cannot_be_closed(
    close: Harness,
) -> None:
    _integration_green(close)
    close.write("gh_issue_close_fails", "")
    result = close.close_task(close.extra)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "gh issue close #282 失敗" in result.stderr
    assert "未刪除任何東西" in result.stderr
    assert _json_line(result)["issue_close"] == "failed"
    assert not [c for c in close.calls("orca") if c.startswith(DELETING)]
    assert close.wt.is_dir() and "task/282-dryrun" in close.branches()


def test_close_task_rerun_goes_on_when_the_issue_is_already_closed(
    close: Harness,
) -> None:
    """#332 review 3: a rerun after a failed delete step finds the Issue closed."""
    _integration_green(close)
    close.answer("gh_issue_view", {"state": "CLOSED"})
    # Were the close tried, it would fail: it must not be.
    close.write("gh_issue_close_fails", "")
    result = close.close_task(close.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    assert line["issue_close"] == "already_closed" and line["board"] == "完成"
    assert not _issue_closes(close)
    assert not close.wt.exists() and not close.extra.exists()
    assert "task/282-dryrun" not in close.branches()


def test_close_task_takes_a_failed_close_of_an_issue_now_closed_as_closed(
    close: Harness,
) -> None:
    """The close errs, yet the Issue reads back closed: cleanup goes on."""
    _integration_green(close)
    close.answer("gh_issue_view", {"state": "OPEN"})
    close.write("gh_issue_close_fails", "")
    close.write("gh_issue_close_sets_closed", "")
    result = close.close_task(close.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _json_line(result)["issue_close"] == "closed"
    assert len(_issue_closes(close)) == 1
    assert not close.wt.exists() and not close.extra.exists()


@pytest.mark.parametrize("base", ["release/v1", "task/999-other", "feat/other"])
def test_close_task_refuses_a_pr_into_a_branch_that_is_not_long_lived(
    close: Harness, base: str
) -> None:
    """#332 review 2: only master and the integration branches are cleanup targets."""
    _merged_into(close, base)
    close.answer(
        f"gh_run_list_{base.replace('/', '_')}",
        [{"headSha": MERGE_SHA, "status": "completed", "conclusion": "success"}],
    )
    result = close.close_task(close.extra)
    assert result.returncode == 1, result.stdout + result.stderr
    assert (
        f"目標分支 {base} 不是 master 或長期整合分支（{INTEGRATION}）" in result.stderr
    )
    assert not _run_branches(close)
    _assert_nothing_deleted(close)


def test_close_task_refuses_a_pr_into_feat_docker_now_that_it_reached_master(
    close: Harness,
) -> None:
    """AC-1 (#428): feat/docker reached master (PR #420) and is no longer an integration
    branch: the repository's own close_task.sh refuses a PR into it, deleting nothing.

    It reads the repository's list on purpose (#448): the line below copies the real
    script over the sandbox one, whose list the other tests rewrite to INTEGRATION. So
    the test fails if feat/docker, or any branch listed in the repository, is back in
    ``integration_branches``; it is not a test of the sandbox list.
    """
    shutil.copyfile(OPS / "close_task.sh", close.ops / "close_task.sh")
    _merged_into(close, "feat/docker")
    close.answer(
        "gh_run_list_feat_docker",
        [{"headSha": MERGE_SHA, "status": "completed", "conclusion": "success"}],
    )
    result = close.close_task(close.extra)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "目標分支 feat/docker 不是 master 或長期整合分支" in result.stderr
    assert not _run_branches(close)
    _assert_nothing_deleted(close)


@pytest.mark.parametrize("base", ["master", INTEGRATION])
def test_close_task_without_integration_branches_takes_only_master(
    close: Harness, base: str
) -> None:
    """#428: an empty integration_branches=() is valid; a PR into master is closed as
    before, a PR into any other branch is refused and the message says there is none."""
    close.integration_branches()
    if base != "master":
        _integration_green(close)
    result = close.close_task(close.extra)
    if base == "master":
        assert result.returncode == 0, result.stdout + result.stderr
        line = _json_line(result)
        assert line["base"] == "master" and line["issue_close"] == "not_needed"
        assert _docker_steps(line) == [
            "docker_none",
            "docker_prune_skipped:no_task_resources",
        ]
        assert not close.wt.exists() and not close.extra.exists()
    else:
        assert result.returncode == 1, result.stdout + result.stderr
        assert (
            f"目標分支 {INTEGRATION} 不是 master 或長期整合分支（目前沒有）"
            in result.stderr
        )
        assert not _run_branches(close)
        _assert_nothing_deleted(close)


def test_close_task_no_board_leaves_the_issue_open(close: Harness) -> None:
    _integration_green(close)
    result = close.run(
        "close_task.sh", "282", "--no-board", "--extra-dir", close.extra.as_posix()
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert _json_line(result)["issue_close"] == "skipped"
    assert not _issue_closes(close)


@pytest.mark.parametrize(
    "state, runs, error",
    [
        ("OPEN", None, "PR 尚未合併"),
        ("MERGED", [], f"{INTEGRATION} 上 merge commit bbbbbbbbb 的 CI 是 missing"),
        (
            "MERGED",
            [{"headSha": MERGE_SHA, "status": "in_progress", "conclusion": ""}],
            f"{INTEGRATION} 上 merge commit bbbbbbbbb 的 CI 是 pending",
        ),
        (
            "MERGED",
            [{"headSha": MERGE_SHA, "status": "completed", "conclusion": "failure"}],
            f"{INTEGRATION} 上 merge commit bbbbbbbbb 的 CI 是 failure",
        ),
        (
            "MERGED",
            [
                {"headSha": "c" * 40, "status": "completed", "conclusion": "failure"},
                {"headSha": MERGE_SHA, "status": "completed", "conclusion": "success"},
            ],
            f"{INTEGRATION} 最新一次 CI 是 failure",
        ),
    ],
    ids=["not-merged", "no-run", "pending", "failure", "newer-run-red"],
)
def test_close_task_deletes_nothing_when_a_pr_into_an_integration_branch_is_not_done(
    close: Harness, state: str, runs: list | None, error: str
) -> None:
    """AC-2 (#332): master's CI is green for the merge commit, INTEGRATION's is not."""
    _merged_into(close, INTEGRATION, state)
    if runs is not None:
        close.answer(INTEGRATION_RUNS, runs)
    result = close.close_task(close.extra)
    assert result.returncode == 1, result.stdout + result.stderr
    assert error in result.stderr and "未刪除任何東西" in result.stderr
    # A merge commit the branch list does not show is looked up by itself (#542), also
    # on INTEGRATION.
    lookups = 2 if runs == [] else 1
    assert _run_branches(close) == ([] if state == "OPEN" else [INTEGRATION] * lookups)
    _assert_nothing_deleted(close)


def test_close_task_deletes_nothing_when_the_branch_is_not_in_the_integration_branch(
    close: Harness,
) -> None:
    _merged_into(close, INTEGRATION)
    close.answer(
        INTEGRATION_RUNS,
        [{"headSha": MERGE_SHA, "status": "completed", "conclusion": "success"}],
    )
    close.write("git_ancestor_exit", "1")
    result = close.close_task(close.extra)
    assert result.returncode == 1, result.stdout + result.stderr
    assert f"不在 origin/{INTEGRATION} 的 commit" in result.stderr
    _assert_nothing_deleted(close)


@pytest.mark.parametrize("base", [None, "", "-x", "a..b", "a b"])
def test_close_task_deletes_nothing_without_a_readable_target_branch(
    close: Harness, base: str | None
) -> None:
    pr = {
        "number": 290,
        "state": "MERGED",
        "mergeCommit": {"oid": MERGE_SHA},
        "headRefName": "task/282-dryrun",
    }
    if base is not None:
        pr["baseRefName"] = base
    close.answer("gh_pr_list", [pr])
    result = close.close_task(close.extra)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "目標分支" in result.stderr
    assert not _run_branches(close)
    _assert_nothing_deleted(close)


@pytest.mark.parametrize(
    "which",
    [
        "data-dir",
        "data-subdir",
        "named-stock-lab-data",
        "repo-root",
        "inside-repo",
        "other-worktree",
        "home",
    ],
)
def test_close_task_refuses_an_extra_dir_it_must_not_delete(
    close: Harness, which: str
) -> None:
    (close.data / "logs" / "keep.log").write_text("k", encoding="utf-8")
    named = close.root / "elsewhere" / "stock-lab-data" / "x"
    named.mkdir(parents=True)
    (close.repo / "keep.txt").write_text("k", encoding="utf-8")
    (close.home / "keep.txt").write_text("k", encoding="utf-8")
    path = {
        "data-dir": close.data,
        "data-subdir": close.data / "logs",
        "named-stock-lab-data": named,
        "repo-root": close.repo,
        "inside-repo": close.ops,
        "other-worktree": close.other,
        "home": close.home,
    }[which]
    result = close.close_task(close.extra, path)
    # The protected stand-ins first: with the first refusal removed, remove_tree's own
    # guard_dir must still keep them (the run then fails later with exit 3).
    assert (close.data / "logs" / "keep.log").is_file() and named.is_dir()
    assert (close.repo / "keep.txt").is_file() and (
        close.ops / "close_task.sh"
    ).is_file()
    assert (close.home / "keep.txt").is_file() and path.is_dir()
    assert (close.other / "keep.txt").is_file()
    assert result.returncode == 1, result.stdout + result.stderr
    _assert_nothing_deleted(close)


# --- close_task.sh: the repositories left in an --extra-dir (#2008) ------------------
# #1950 and #2004: the clone a trial run was made from stopped the close, and each time a
# person made the same checks by hand. The clones here are real, made by the real git; only
# what extra_repos runs gets it (--no-optional-locks), the rest keeps the fake.
REAL_GIT = shutil.which("git")


def _real(cwd: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    result = subprocess.run(
        [REAL_GIT, "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert result.returncode == 0, f"git {args}: {result.stderr}"
    return result.stdout.strip()


def _commit(repo: Path, name: str) -> str:
    (repo / name).write_text(name, encoding="utf-8")
    _real(repo, "add", name)
    _real(repo, "commit", "-q", "-m", name)
    return _real(repo, "rev-parse", "HEAD")


@pytest.fixture
def cloned(close: Harness) -> Harness:
    """close with a management checkout of real commits and a clean clone in t282/src."""
    fake = close.bin / "git"
    fake.rename(close.bin / "git-fake")
    fake.write_text(
        "#!/usr/bin/env bash\n"
        f'[ "$1" = --no-optional-locks ] && exec "{Path(REAL_GIT).as_posix()}" "$@"\n'
        'exec "$(dirname "${BASH_SOURCE[0]}")/git-fake" "$@"\n',
        encoding="utf-8",
        newline="\n",
    )
    fake.chmod(0o755)
    _real(close.repo, "init", "-q", "-b", "master")
    (close.repo / ".gitignore").write_text("*.log\n", encoding="utf-8")
    _real(close.repo, "add", ".gitignore")
    _real(close.repo, "commit", "-q", "-m", "ignore")
    close.head = _commit(close.repo, "a.txt")
    _real(close.repo, "update-ref", "refs/remotes/origin/master", close.head)
    close.clone = close.extra / "src"
    _real(close.root, "clone", "-q", str(close.repo), str(close.clone))
    # A second clean one, sorted first: it must outlive a refusal of the other.
    _real(close.root, "clone", "-q", str(close.repo), str(close.extra / "ok"))
    return close


def _clone_steps(result: subprocess.CompletedProcess) -> list[str]:
    return [s for s in _json_line(result)["steps"] if s.startswith("extra_clone")]


def test_close_task_deletes_clean_clones_and_names_their_heads(cloned: Harness) -> None:
    # A merged branch besides HEAD, and a detached HEAD, lose nothing either.
    _real(cloned.clone, "branch", "merged", "HEAD~1")
    _real(cloned.clone, "tag", "-a", "-m", "only here", "annotated", "HEAD~1")
    # As v1.0: published, so the management checkout has it, but not in master.
    _real(cloned.repo, "checkout", "-q", "-b", "release")
    _commit(cloned.repo, "released.txt")
    _real(cloned.repo, "tag", "-a", "-m", "v1.0", "v1.0")
    _real(cloned.clone, "fetch", "-q", "--tags")
    _real(cloned.clone, "checkout", "-q", "--detach", "HEAD~1")
    older = _real(cloned.clone, "rev-parse", "HEAD")
    result = cloned.close_task(cloned.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not cloned.extra.exists() and not cloned.wt.exists()
    assert _clone_steps(result) == [
        f"extra_clone_removed:{(cloned.extra / 'ok').as_posix()}:{cloned.head}",
        f"extra_clone_removed:{cloned.clone.as_posix()}:{older}",
    ]
    assert (cloned.target / "keep.txt").is_file() and (cloned.repo / ".git").is_dir()


def _edit(h: Harness) -> None:
    (h.clone / "a.txt").write_text("changed", encoding="utf-8")


def _stage(h: Harness) -> None:
    _edit(h)
    _real(h.clone, "add", "a.txt")


def _stash(h: Harness) -> None:
    _edit(h)
    _real(h.clone, "stash")


def _other_branch(h: Harness) -> None:
    _real(h.clone, "checkout", "-q", "-b", "other")
    _commit(h.clone, "other.txt")
    _real(h.clone, "checkout", "-q", "master")


def _known_not_merged(h: Harness) -> None:
    """The management checkout has the commit, on a branch that is not merged."""
    _commit(h.clone, "b.txt")
    _real(h.repo, "fetch", "-q", str(h.clone), "HEAD:refs/heads/fetched")


def _detached(h: Harness) -> None:
    _real(h.clone, "checkout", "-q", "--detach")
    _commit(h.clone, "b.txt")


def _hide(flag: str):
    def make(h: Harness) -> None:
        _real(h.clone, "update-index", flag, "a.txt")
        _edit(h)

    return make


def _elsewhere(h: Harness) -> None:
    """core.worktree points at the clean clone beside it."""
    _edit(h)
    _real(h.clone, "config", "core.worktree", str(h.extra / "ok"))


def _ref(*args: str):
    """A commit only the ref git ARGS makes points to."""

    def make(h: Harness) -> None:
        _real(h.clone, "checkout", "-q", "--detach")
        _commit(h.clone, "b.txt")
        _real(h.clone, *args)
        _real(h.clone, "checkout", "-q", "master")

    return make


def _same_tag_elsewhere(h: Harness) -> None:
    """The management checkout has a tag of that name, at another commit."""
    _ref("tag", "wip")(h)
    _real(h.repo, "tag", "wip")


def _submodule(h: Harness) -> None:
    (h.clone / ".git" / "modules" / "x").mkdir(parents=True)


def _linked_worktree(h: Harness) -> None:
    _real(h.clone, "worktree", "add", "-q", "--detach", str(h.root / "linked"))


def _worktree_file(h: Harness) -> None:
    _real(h.repo, "worktree", "add", "-q", "--detach", str(h.extra / "wt"))


def _nested(h: Harness) -> None:
    """A repository of its own inside the clone, in a directory git status names."""
    _real(h.root, "init", "-q", str(h.clone / "inner"))
    _commit(h.clone / "inner", "b.txt")


def _put(name: str, text: str):
    def make(h: Harness) -> None:
        (h.clone / name).write_text(text, encoding="utf-8")

    return make


def _git_link(h: Harness) -> None:
    (h.clone / ".git").rename(h.root / "moved.git")
    _link(h.root / "moved.git", h.clone / ".git")


NOT_CLEAN = {
    "uncommitted": (_edit, "未 commit 的改動（a.txt）"),
    "staged": (_stage, "未 commit 的改動（a.txt）"),
    "untracked": (_put("new.txt", "x"), "未追蹤的檔（new.txt）"),
    "ignored": (_put("run.log", "x"), "被忽略的檔（run.log）"),
    "stash": (_stash, "有 stash"),
    "head not pushed": (lambda h: _commit(h.clone, "b.txt"), "：HEAD（"),
    "detached head not pushed": (_detached, "：HEAD（"),
    "pushed, not merged": (_known_not_merged, "：HEAD（"),
    "another branch not pushed": (_other_branch, "：refs/heads/other（"),
    "only a tag": (_ref("tag", "wip"), "：refs/tags/wip（"),
    "only an annotated tag": (
        _ref("tag", "-a", "-m", "x", "wip"),
        "：refs/tags/wip（",
    ),
    "another tag of that name": (_same_tag_elsewhere, "：refs/tags/wip（"),
    "only another ref": (
        _ref("update-ref", "refs/wip/x", "HEAD"),
        "：refs/wip/x（",
    ),
    "notes": (_ref("notes", "add", "-m", "x", "master"), "：refs/notes/commits（"),
    "submodule": (_submodule, "有submodule"),
    "no HEAD": (lambda h: (h.clone / ".git" / "HEAD").unlink(), "讀不到 HEAD"),
    "broken index": (_put(".git/index", "junk"), "讀不到工作樹狀態"),
    "broken branch": (_put(".git/refs/heads/x", "junk"), "讀不到 refs"),
    "broken stash": (_put(".git/refs/stash", "junk"), "讀不到 refs"),
    "worktree file": (_worktree_file, ".git 是檔案（worktree 或 submodule）"),
    ".git is a link": (_git_link, ".git 是連結"),
    "its worktree elsewhere": (_linked_worktree, "有別的 worktree"),
    "assume-unchanged": (_hide("--assume-unchanged"), "git status 不看的檔"),
    "skip-worktree": (_hide("--skip-worktree"), "git status 不看的檔"),
    "core.worktree": (_elsewhere, "未 commit 的改動（a.txt）"),
    "nested": (_nested, "未追蹤的檔（inner/）"),
}


@pytest.mark.parametrize("case", NOT_CLEAN)
def test_close_task_deletes_nothing_when_a_clone_has_something_to_lose(
    cloned: Harness, case: str
) -> None:
    make, expected = NOT_CLEAN[case]
    make(cloned)
    result = cloned.close_task(cloned.extra)
    assert result.returncode == 1, result.stdout + result.stderr
    assert expected in result.stderr and "未刪除任何東西" in result.stderr
    _assert_nothing_deleted(cloned)
    assert (cloned.clone / "a.txt").is_file() and (cloned.clone / ".git").exists()
    assert (cloned.extra / "ok" / ".git").is_dir()


@pytest.mark.parametrize("flag", ["--assume-unchanged", "--skip-worktree"])
def test_close_task_sees_a_hidden_change_from_a_directory_inside_the_clone(
    cloned: Harness, flag: str
) -> None:
    """git ls-files lists only what is under the current directory."""
    _hide(flag)(cloned)
    (cloned.clone / "sub").mkdir()
    result = cloned.run_bash(
        'cd "$1" && shift && exec bash "$@"',
        (cloned.clone / "sub").as_posix(),
        (cloned.ops / "close_task.sh").as_posix(),
        *("282", "--extra-dir", cloned.extra.as_posix()),
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert "git status 不看的檔" in result.stderr
    _assert_nothing_deleted(cloned)
    assert (cloned.clone / "a.txt").read_text(encoding="utf-8") == "changed"


def test_close_task_takes_a_clone_whose_head_is_in_the_merge_commit(
    cloned: Harness,
) -> None:
    """A PR merged into a long-lived branch: its merge commit is not in master."""
    merge = _commit(cloned.repo, "merged.txt")
    _real(cloned.clone, "pull", "-q", "--ff-only")
    pr = json.loads((cloned.fake / "gh_pr_list.json").read_text("utf-8"))
    pr[0]["mergeCommit"]["oid"] = merge
    cloned.answer("gh_pr_list", pr)
    run = {"headSha": merge, "status": "completed", "conclusion": "success"}
    cloned.answer("gh_run_list", [run])
    result = cloned.close_task(cloned.extra, FAKE_MERGE_SHA=merge)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not cloned.extra.exists()
    assert f"extra_clone_removed:{cloned.clone.as_posix()}:{merge}" in _clone_steps(
        result
    )


def test_close_task_checks_every_extra_dir_for_clones_first(cloned: Harness) -> None:
    second = cloned.root / "t282-more"
    _real(cloned.root, "clone", "-q", str(cloned.repo), str(second / "src"))
    (second / "src" / "new.txt").write_text("x", encoding="utf-8")
    result = cloned.close_task(cloned.extra, second)
    assert result.returncode == 1, result.stdout + result.stderr
    _assert_nothing_deleted(cloned)
    assert cloned.clone.is_dir() and (second / "src" / "new.txt").is_file()


@pytest.mark.parametrize("how", ["edit", "commit-in-master", "git-gone"])
def test_close_task_keeps_the_extra_dirs_when_a_clone_changed_after_the_check(
    cloned: Harness, how: str
) -> None:
    """The worktree goes between the check and the --extra-dir: the clones are read again,
    all of them before the first directory is deleted."""
    second = cloned.root / "t282-more"
    _real(cloned.root, "clone", "-q", str(cloned.repo), str(second / "src"))
    src = f'"$SANDBOX/{second.name}/src"'
    change = {
        "edit": f"echo x >{src}/a.txt",
        "commit-in-master": f'"{Path(REAL_GIT).as_posix()}" -C {src} reset -q --hard HEAD~1',
        "git-gone": f"rm -rf {src}/.git",
    }[how]
    cloned.write("orca_worktree_rm.hook", change + "\n")
    result = cloned.close_task(cloned.extra, second)
    assert result.returncode == 3, result.stdout + result.stderr
    assert "暫存目錄都沒刪" in result.stderr
    assert (cloned.clone / "a.txt").is_file()
    assert (second / "src" / ".gitignore").is_file()
    assert not _clone_steps(result)


def test_close_task_keeps_an_extra_dir_whose_clone_changed_while_another_went(
    cloned: Harness,
) -> None:
    """The first directory's rm writes into the second one's clone."""
    second = cloned.root / "t282-more"
    _real(cloned.root, "clone", "-q", str(cloned.repo), str(second / "src"))
    rm = cloned.bin / "rm"
    rm.write_text(
        "#!/usr/bin/env bash\n"
        f'[ "$*" = "-rf -- {cloned.extra.as_posix()}" ]'
        f' && echo x >"{(second / "src" / "new.txt").as_posix()}"\n'
        f'exec "{Path(shutil.which("rm")).as_posix()}" "$@"\n',
        encoding="utf-8",
        newline="\n",
    )
    rm.chmod(0o755)
    result = cloned.close_task(cloned.extra, second)
    assert result.returncode == 3, result.stdout + result.stderr
    assert "這個目錄沒刪" in result.stderr and "new.txt" in result.stderr
    assert not cloned.extra.exists()
    assert (second / "src" / "new.txt").is_file()
    assert (second / "src" / ".git").is_dir()


def test_close_task_refuses_a_clone_under_a_directory_it_cannot_read(
    cloned: Harness,
) -> None:
    if os.name == "nt" or os.geteuid() == 0:
        pytest.skip("chmod does not stop this user")
    hidden = cloned.extra / "zz"
    hidden.mkdir(mode=0)
    try:
        result = cloned.close_task(cloned.extra)
        assert result.returncode == 1, result.stdout + result.stderr
        assert "讀不到目錄" in result.stderr
        _assert_nothing_deleted(cloned)
    finally:
        hidden.chmod(0o700)


# What a pytest run killed in a container leaves (#2004): its record went with the
# container, so no later run clears the repository.
TOKEN = "0123456789abcdef" * 2


def _basetemp(h: Harness, test_dir: str = "test_it0") -> Path:
    """t282/b1 with the marker; returns the .git (not made) of a test's repository."""
    base = h.extra / "b1"
    git = base / test_dir / "repo" / ".git"
    git.parent.mkdir(parents=True)
    (base / f".pytest-run-{TOKEN}").write_text("", encoding="utf-8")
    return git


def _config(url: str) -> str:
    return f'[remote "origin"]\n\turl = {url}\n'


def _fake_repo(git: Path, config: str | None = None) -> None:
    git.mkdir()
    if config is not None:
        (git / "config").write_text(config, encoding="utf-8")


def test_close_task_deletes_what_a_killed_pytest_run_left(cloned: Harness) -> None:
    """The real conftest.py writes the marker here: one written another way leaves the
    close refused, and this test red."""
    temp, killed = _inner_pytest(cloned, fail=True, kill=True)
    assert killed.returncode == 3, killed.stdout + killed.stderr
    [left] = _repositories(temp)
    temp.rename(cloned.extra / "pt")
    result = cloned.close_task(cloned.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not cloned.extra.exists()
    repo = (cloned.extra / "pt" / left).parent.as_posix()
    steps = _json_line(result)["steps"]
    assert f"extra_pytest_repo_removed:{repo}" in steps
    assert len(_clone_steps(result)) == 2


def test_the_pytest_marker_is_named_as_conftest_names_it(
    request, tmp_path: Path
) -> None:
    run = _conftest(request)._register(tmp_path, tmp_path / "runs")
    os.close(run.fd)
    spec = importlib.util.spec_from_file_location("cj", OPS / "coordinator_json.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    assert tool.PYTEST_MARKER.fullmatch(run.marker.name), run.marker.name
    assert run.marker.stat().st_size == 0
    assert tool.PYTEST_TMP_PATH.fullmatch(tmp_path.name), tmp_path.name


@pytest.mark.parametrize("case", ["empty", "local remote", "gone", "inside"])
def test_close_task_deletes_a_fake_repository_in_a_basetemp(
    cloned: Harness, case: str
) -> None:
    git = _basetemp(cloned)
    if case == "gone":
        git.write_text("gitdir: /nowhere/x\n", encoding="utf-8")
    elif case == "inside":
        (git.parent / "real").mkdir()
        git.write_text("gitdir: real\n", encoding="utf-8")
    else:
        _fake_repo(git, _config("/srv/x.git") if case == "local remote" else None)
    result = cloned.close_task(cloned.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not cloned.extra.exists()
    step = f"extra_pytest_repo_removed:{git.parent.as_posix()}"
    assert step in _json_line(result)["steps"]


def _mark(change):
    """A fake repository in a basetemp whose marker CHANGE alters."""

    def make(h: Harness) -> None:
        git = _basetemp(h)
        _fake_repo(git)
        change(h.extra / "b1" / f".pytest-run-{TOKEN}")

    return make


def _marker_link(marker: Path) -> None:
    marker.unlink()
    (marker.parent / "empty").write_text("", encoding="utf-8")
    marker.symlink_to(marker.parent / "empty")


def _in_basetemp(text: str | None = None, config: str | None = None):
    """A test's .git: a file with TEXT, or a directory with CONFIG."""

    def make(h: Harness) -> None:
        git = _basetemp(h)
        if text is None:
            _fake_repo(git, config)
        else:
            git.write_text(text.format(outside=h.target), encoding="utf-8")

    return make


def _basetemp_git_link(h: Harness) -> None:
    _link(h.target, _basetemp(h))


def _outside_the_basetemp(h: Harness) -> None:
    _basetemp(h)
    (h.extra / "test_it0" / "repo" / ".git").mkdir(parents=True)


NOT_PYTEST = {
    "outside the basetemp": (_outside_the_basetemp, "讀不到 HEAD"),
    "no marker": (_mark(Path.unlink), "讀不到 HEAD"),
    "marker not empty": (_mark(lambda m: m.write_text("x")), "讀不到 HEAD"),
    "another name": (_mark(lambda m: m.rename(f"{m}0")), "讀不到 HEAD"),
    "marker is a link": (_mark(_marker_link), "讀不到 HEAD"),
    "not a tmp_path": (lambda h: _fake_repo(_basetemp(h, "src")), "讀不到 HEAD"),
    "https remote": (
        _in_basetemp(config=_config("https://example.invalid/x")),
        "讀不到 HEAD",
    ),
    "ssh remote": (
        _in_basetemp(config=_config("git@example.invalid:x")),
        "讀不到 HEAD",
    ),
    "broken config": (_in_basetemp(config="[remote"), "讀不到 config"),
    "file pointing outside": (_in_basetemp("gitdir: {outside}\n"), "pytest 暫存以外"),
    "file not understood": (_in_basetemp("junk"), "讀不懂 .git 檔"),
    ".git is a link": (_basetemp_git_link, ".git 是連結"),
}


@pytest.mark.parametrize("case", NOT_PYTEST)
def test_close_task_deletes_nothing_when_a_repository_may_not_be_pytests(
    cloned: Harness, case: str
) -> None:
    make, expected = NOT_PYTEST[case]
    make(cloned)
    result = cloned.close_task(cloned.extra)
    assert result.returncode == 1, result.stdout + result.stderr
    assert expected in result.stderr, result.stderr
    _assert_nothing_deleted(cloned)
    assert cloned.clone.is_dir() and (cloned.extra / "b1").is_dir()


def test_close_task_deletes_nothing_while_the_pytest_run_is_going(
    cloned: Harness, request
) -> None:
    _fake_repo(_basetemp(cloned))
    marker = cloned.extra / "b1" / f".pytest-run-{TOKEN}"
    held = _conftest(request)._hold(marker)
    assert held is not None
    try:
        result = cloned.close_task(cloned.extra)
    finally:
        os.close(held)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "pytest 還在跑" in result.stderr
    _assert_nothing_deleted(cloned)


def test_close_task_keeps_a_fake_repository_when_a_clone_is_refused(
    cloned: Harness,
) -> None:
    git = _basetemp(cloned)
    _fake_repo(git)
    _edit(cloned)
    result = cloned.close_task(cloned.extra)
    assert result.returncode == 1, result.stdout + result.stderr
    _assert_nothing_deleted(cloned)
    assert git.is_dir() and cloned.clone.is_dir()


# --- close_task.sh: files a doc or comment names stay (#1545) ----------------------
# #813: a source PDF in t813/source/ the 回報 named; #1541: t1541/q and t1541/out that
# docs/spec/evidence.md named. Both were deleted by --extra-dir with no evidence/<n>.

EVIDENCE_SOURCES = ("docs", "issue-body", "issue-comment", "pr-body", "pr-comment")


def _ev_comment(cid: int, body: str, author: str = "OWNER") -> dict:
    return {"id": cid, "body": body, "author_association": author}


def _evidence_files(h: Harness) -> None:
    (h.extra / "q").mkdir()
    (h.extra / "q" / "q1.py").write_text("select 1", encoding="utf-8")
    (h.extra / "task").mkdir()
    (h.extra / "task" / "task.md").write_text("task", encoding="utf-8")


def _name_it(h: Harness, source: str, text: str) -> None:
    if source == "docs":
        h.write("git_grep.txt", f"origin/master:docs/spec/evidence.md:11002:{text}\n")
    elif source == "issue-body":
        h.answer("gh_issue_body", {"body": text})
    elif source == "issue-comment":
        h.answer("gh_comments_282", [_ev_comment(7643992945, text)])
    elif source == "pr-body":
        pr = json.loads((h.fake / "gh_pr_list.json").read_text(encoding="utf-8"))
        pr[0]["body"] = text
        h.answer("gh_pr_list", pr)
    else:
        h.answer("gh_comments_290", [_ev_comment(6914957748, text, "MEMBER")])


def _evidence_refused(h: Harness, result: subprocess.CompletedProcess) -> str:
    assert result.returncode == 1, result.stdout + result.stderr
    error = _json_line(result)["error"]
    assert "未刪除任何東西" in error
    _assert_nothing_deleted(h)
    assert (h.extra / "q" / "q1.py").is_file()
    return error


@pytest.mark.parametrize("source", EVIDENCE_SOURCES)
def test_close_task_keeps_an_extra_dir_whose_file_is_named(
    close: Harness, source: str
) -> None:
    """A file under --extra-dir that a doc, the Issue or the PR names, with no
    evidence/<n>: nothing deleted, and the error says where and where to move it."""
    _evidence_files(close)
    _name_it(close, source, f"腳本在 `~/{close.extra.name}/q/q1.py`。")
    error = _evidence_refused(close, close.close_task(close.extra))
    where = {
        "docs": "docs/spec/evidence.md:11002",
        "issue-body": "#282 本文",
        "issue-comment": "#282 留言 7643992945",
        "pr-body": "PR #290 本文",
        "pr-comment": "PR #290 留言 6914957748",
    }[source]
    assert f"{where} 寫到 {close.extra.as_posix()}/q" in error
    assert f"{(close.data / 'evidence' / '282').as_posix()}/" in error
    assert "--no-evidence-needed" in error


def test_close_task_keeps_home_t_issue_named_without_extra_dir(close: Harness) -> None:
    """~/t<issue> not given as --extra-dir: the host sweep would delete it in this run."""
    home_t = close.home / "t282"
    (home_t / "out").mkdir(parents=True)
    (home_t / "out" / "q1.json").write_text("{}", encoding="utf-8")
    close.write(
        "git_grep.txt", "origin/master:docs/x.md:3:輸出在 /Users/me/t282/out/q1.json\n"
    )
    result = close.run("close_task.sh", "282")
    assert result.returncode == 1, result.stdout + result.stderr
    assert f"docs/x.md:3 寫到 {home_t.as_posix()}/out" in _json_line(result)["error"]
    assert (home_t / "out" / "q1.json").is_file() and close.wt.is_dir()


@pytest.mark.parametrize(
    "case",
    ["outsider-comment", "task-file", "not-there", "the-dir-itself", "other-task"],
)
def test_close_task_goes_on_when_nothing_under_the_dir_is_named(
    close: Harness, case: str
) -> None:
    """Anyone may comment on the public repo: an outsider's comment does not hold the
    close. The task file, a name not under the dir and the dir itself do not either."""
    _evidence_files(close)
    name = close.extra.name
    if case == "outsider-comment":
        close.answer(
            "gh_comments_282", [_ev_comment(1, f"看 ~/{name}/q/q1.py", "NONE")]
        )
    else:
        text = {
            "task-file": f"任務檔 /Users/me/{name}/task/task.md",
            "not-there": f"~/{name}/gone/x.txt",
            "the-dir-itself": f"worktree 外暫存目錄：`/Users/me/{name}`、~/{name}/",
            "other-task": f"~/{name}0/q/q1.py、~/x{name}/q/",
        }[case]
        _name_it(close, "issue-comment", text)
    result = close.close_task(close.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "evidence_not_referenced" in _json_line(result)["steps"]
    assert not close.extra.exists()


def _sums(directory: Path, text: str | None = None) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "q1.py").write_text("select 1", encoding="utf-8")
    import hashlib

    digest = hashlib.sha256(b"select 1").hexdigest()
    (directory / "SHA256SUMS").write_text(
        text if text is not None else f"{digest}  q1.py\n", encoding="utf-8"
    )


def _sums_kept(evidence: Path, files: dict[str, str]) -> None:
    """evidence/<n>/ holding FILES (relative path -> text) under their first-level names,
    with a SHA256SUMS every line of which checks out."""
    import hashlib

    lines = []
    for name, text in files.items():
        path = evidence / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        lines.append(f"{digest}  {name}\n")
    (evidence / "SHA256SUMS").write_text("".join(lines), encoding="utf-8")


def test_close_task_deletes_a_named_dir_once_the_evidence_checks_out(
    close: Harness,
) -> None:
    """Moved under its first-level name (~/t282/q/q1.py -> evidence/282/q/q1.py) with a
    SHA256SUMS that checks out: deleted."""
    _evidence_files(close)
    _name_it(close, "docs", f"~/{close.extra.name}/q/q1.py")
    evidence = close.data / "evidence" / "282"
    _sums_kept(evidence, {"q/q1.py": "select 1"})
    result = close.close_task(close.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"evidence_verified:{evidence.as_posix()}" in _json_line(result)["steps"]
    assert not close.extra.exists() and (evidence / "q" / "q1.py").is_file()


def test_close_task_refuses_a_named_name_missing_from_checked_out_evidence(
    close: Harness,
) -> None:
    """#1557 (PR #1554 review, suggestion 1): only q/ moved, out/ named too. SHA256SUMS
    checks out, yet out is not under evidence/282/, so nothing is deleted."""
    _evidence_files(close)
    (close.extra / "out").mkdir()
    (close.extra / "out" / "q4.txt").write_text("4", encoding="utf-8")
    _name_it(
        close,
        "pr-body",
        f"~/{close.extra.name}/q/q1.py、~/{close.extra.name}/out/q4.txt",
    )
    evidence = close.data / "evidence" / "282"
    _sums_kept(evidence, {"q/q1.py": "select 1"})
    error = _evidence_refused(close, close.close_task(close.extra))
    assert f"PR #290 本文 寫到 {close.extra.as_posix()}/out" in error
    assert f"{close.extra.as_posix()}/q →" not in error
    # Both refusals carry the example `~/t282/out/… 搬成 <evidence>/out/…`: the arrow
    # is only in the line listing what is missing (PR #1562 review).
    assert f"→ {evidence.as_posix()}/out" in error and "驗得過" in error
    assert "照原名搬" in error
    assert "--no-evidence-needed" in error
    assert (close.extra / "out" / "q4.txt").is_file()


def test_close_task_refuses_evidence_moved_without_its_first_level_name(
    close: Harness,
) -> None:
    """#1557 scope 2: ~/t282/q/q1.py moved flat to evidence/282/q1.py does not count;
    the first-level name q has to be kept."""
    _evidence_files(close)
    _name_it(close, "docs", f"~/{close.extra.name}/q/q1.py")
    evidence = close.data / "evidence" / "282"
    _sums_kept(evidence, {"q1.py": "select 1"})
    error = _evidence_refused(close, close.close_task(close.extra))
    assert f"docs/spec/evidence.md:11002 寫到 {close.extra.as_posix()}/q" in error
    assert f"→ {evidence.as_posix()}/q" in error and "驗得過" in error


@pytest.mark.parametrize("kept", [True, False], ids=["kept", "missing"])
def test_close_task_checks_a_named_file_at_the_first_level(
    close: Harness, kept: bool
) -> None:
    """#1557: ~/t282/report.txt named; evidence/282/report.txt there lets the close go
    on, missing refuses it."""
    _evidence_files(close)
    (close.extra / "report.txt").write_text("r", encoding="utf-8")
    _name_it(close, "issue-comment", f"報告在 ~/{close.extra.name}/report.txt")
    evidence = close.data / "evidence" / "282"
    _sums_kept(evidence, {"report.txt": "r"} if kept else {"q/q1.py": "select 1"})
    result = close.close_task(close.extra)
    if kept:
        assert result.returncode == 0, result.stdout + result.stderr
        assert f"evidence_verified:{evidence.as_posix()}" in _json_line(result)["steps"]
        assert not close.extra.exists()
    else:
        error = _evidence_refused(close, result)
        assert f"#282 留言 7643992945 寫到 {close.extra.as_posix()}/report.txt" in error
        assert f"→ {evidence.as_posix()}/report.txt" in error


def test_close_task_counts_a_first_level_symlink_in_the_evidence(
    close: Harness,
) -> None:
    """#1557: evidence/282/q a symlink, even a dangling one, counts as there (-L)."""
    _evidence_files(close)
    _name_it(close, "docs", f"~/{close.extra.name}/q/q1.py")
    evidence = close.data / "evidence" / "282"
    _sums_kept(evidence, {"note.txt": "n"})
    (evidence / "q").symlink_to(close.root / "no-such-dir")
    result = close.close_task(close.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"evidence_verified:{evidence.as_posix()}" in _json_line(result)["steps"]
    assert not close.extra.exists()


def test_close_task_records_only_the_reason_when_the_evidence_also_checks_out(
    close: Harness,
) -> None:
    """#1557: --no-evidence-needed comes before the references; with a SHA256SUMS that
    checks out too, the step is evidence_waived alone."""
    _evidence_files(close)
    _name_it(close, "docs", f"~/{close.extra.name}/q/q1.py")
    _sums_kept(close.data / "evidence" / "282", {"note.txt": "n"})
    result = close.run(
        "close_task.sh",
        "282",
        "--extra-dir",
        close.extra.as_posix(),
        "--no-evidence-needed",
        "一次性比對",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    steps = _json_line(result)["steps"]
    assert "evidence_waived:一次性比對" in steps
    assert not [s for s in steps if s.startswith("evidence_verified:")], steps
    assert not close.extra.exists()


def test_close_task_verifies_the_evidence_when_nothing_is_named(close: Harness) -> None:
    """#1557: a SHA256SUMS that checks out and no reference: evidence_verified, not
    evidence_not_referenced."""
    _evidence_files(close)
    evidence = close.data / "evidence" / "282"
    _sums_kept(evidence, {"note.txt": "n"})
    result = close.close_task(close.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    steps = _json_line(result)["steps"]
    assert f"evidence_verified:{evidence.as_posix()}" in steps
    assert "evidence_not_referenced" not in steps
    assert not close.extra.exists()


@pytest.mark.parametrize(
    "fails, says",
    [
        ("gh_comments.fail", "讀不到 #282 的留言"),
        ("gh_comments_290.fail", "讀不到 PR #290 的留言"),
        ("git_grep_fails", "git grep origin/master 失敗"),
    ],
)
def test_close_task_reads_the_references_even_when_the_evidence_checks_out(
    close: Harness, fails: str, says: str
) -> None:
    """#1557: a checked-out SHA256SUMS no longer skips the references, so a read that
    fails refuses as it does without one."""
    _evidence_files(close)
    _sums_kept(close.data / "evidence" / "282", {"q/q1.py": "select 1"})
    close.write(fails, "HTTP 502")
    error = _evidence_refused(close, close.close_task(close.extra))
    assert says in error and "無法確認" in error


@pytest.mark.parametrize(
    "sums, why",
    [
        ("0" * 64 + "  q1.py\n", "SHA256SUMS 對不上：q1.py"),
        ("", "SHA256SUMS 是空的"),
        ("0" * 64 + "  ../t282/q/q1.py\n", "SHA256SUMS 的路徑不在目錄裡"),
        ("0" * 64 + "  missing.txt\n", "SHA256SUMS 列的檔不在：missing.txt"),
        ("q1.py\n", "SHA256SUMS 有讀不懂的列"),
        (None, "SHA256SUMS 讀不到"),
    ],
    ids=["mismatch", "empty", "outside", "missing", "unreadable-line", "no-file"],
)
def test_close_task_refuses_a_named_dir_when_the_evidence_does_not_check_out(
    close: Harness, sums: str | None, why: str
) -> None:
    _evidence_files(close)
    _name_it(close, "docs", f"~/{close.extra.name}/q/q1.py")
    evidence = close.data / "evidence" / "282"
    _sums(evidence, sums)
    if sums is None:
        (evidence / "SHA256SUMS").unlink()
    assert why in _evidence_refused(close, close.close_task(close.extra))


def test_close_task_deletes_a_named_dir_with_a_reason_given(close: Harness) -> None:
    _evidence_files(close)
    _name_it(close, "issue-comment", f"~/{close.extra.name}/q/q1.py")
    result = close.run(
        "close_task.sh",
        "282",
        "--extra-dir",
        close.extra.as_posix(),
        "--no-evidence-needed",
        "q1.py 是一次性比對，結果已貼在留言",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    steps = _json_line(result)["steps"]
    assert "evidence_waived:q1.py 是一次性比對，結果已貼在留言" in steps
    assert not close.extra.exists()


@pytest.mark.parametrize(
    "fails, says",
    [
        ("gh_comments.fail", "讀不到 #282 的留言"),
        ("gh_comments_290.fail", "讀不到 PR #290 的留言"),
        ("git_grep_fails", "git grep origin/master 失敗"),
    ],
)
def test_close_task_refuses_when_the_references_cannot_be_read(
    close: Harness, fails: str, says: str
) -> None:
    _evidence_files(close)
    close.write(fails, "HTTP 502")
    error = _evidence_refused(close, close.close_task(close.extra))
    assert says in error and "無法確認" in error


def test_close_task_refuses_comments_it_cannot_parse(close: Harness) -> None:
    _evidence_files(close)
    close.write("gh_comments_282.json", "<html>502</html>")
    error = _evidence_refused(close, close.close_task(close.extra))
    assert "引用核對失敗：#282 的留言讀不懂" in error


def test_close_task_greps_the_name_of_a_dir_given_with_a_trailing_slash(
    close: Harness,
) -> None:
    """PR #1554 review: --extra-dir .../t282/ left the git grep pattern empty, and
    git grep -e "" printed every line of the repository."""
    _evidence_files(close)
    _name_it(close, "docs", f"~/{close.extra.name}/q/q1.py")
    result = close.run(
        "close_task.sh", "282", "--extra-dir", close.extra.as_posix() + "//"
    )
    _evidence_refused(close, result)
    greps = [c for c in close.calls("git") if " grep " in f" {c} "]
    assert len(greps) == 1 and f" -e {close.extra.name} " in f" {greps[0]} ", greps
    assert " -e  " not in f" {greps[0]} " and not greps[0].endswith("-e")


def test_close_task_checks_every_extra_dir(close: Harness) -> None:
    """Two --extra-dir: a file named under the second one refuses the close, and the
    error names that one."""
    _evidence_files(close)
    second = close.root / "t282b"
    (second / "out").mkdir(parents=True)
    (second / "out" / "q1.json").write_text("{}", encoding="utf-8")
    _name_it(close, "pr-body", "輸出在 ~/t282b/out/q1.json")
    error = _evidence_refused(close, close.close_task(close.extra, second))
    assert f"PR #290 本文 寫到 {second.as_posix()}/out" in error
    assert f"{close.extra.as_posix()}/q" not in error
    assert (second / "out" / "q1.json").is_file()


def test_close_task_lists_ten_references_and_the_count(close: Harness) -> None:
    _evidence_files(close)
    names = [f"n{i:02d}" for i in range(12)]
    for name in names:
        (close.extra / name).mkdir()
    _name_it(
        close, "issue-body", " ".join(f"~/{close.extra.name}/{n}/x" for n in names)
    )
    error = _evidence_refused(close, close.close_task(close.extra))
    assert f"{close.extra.as_posix()}/n09" in error
    assert f"{close.extra.as_posix()}/n10" not in error
    assert "（共 12 處）" in error


def test_close_task_refuses_a_file_as_extra_dir(close: Harness) -> None:
    """PR #1554 review: a file has nothing under it to look for, so it is not taken."""
    path = close.root / "t282.log"
    path.write_text("x", encoding="utf-8")
    result = close.close_task(close.extra, path)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "不是目錄" in _json_line(result)["error"]
    _assert_nothing_deleted(close)
    assert path.is_file()


def test_close_task_says_when_the_evidence_is_only_packed(close: Harness) -> None:
    _evidence_files(close)
    _name_it(close, "docs", f"~/{close.extra.name}/q/q1.py")
    (close.data / "evidence").mkdir(parents=True, exist_ok=True)
    (close.data / "evidence" / "282.tar.zst").write_bytes(b"x")
    error = _evidence_refused(close, close.close_task(close.extra))
    assert "只剩打包的" in error and "282.tar.zst" in error


def test_close_task_memory_rerun_hint_keeps_the_reason(close: Harness) -> None:
    """PR #1554 review: the rerun after a memory failure carries --no-evidence-needed,
    or ~/t<issue> still there would refuse it."""
    _evidence_files(close)
    (close.memory / "MEMORY.md").write_text("", encoding="utf-8")
    result = close.run(
        "close_task.sh",
        "282",
        "--extra-dir",
        close.extra.as_posix(),
        "--no-evidence-needed",
        "一次性 比對",
    )
    assert result.returncode == 3, result.stdout + result.stderr
    error = _json_line(result)["error"]
    assert "記憶檢查失敗" in error
    assert error.endswith("--pr 290 --no-evidence-needed 一次性\\ 比對"), error


def test_evidence_refs_counts_only_trusted_comments(h: Harness, tmp_path) -> None:
    """cj evidence-refs on its own (#1545): an outsider's comment names nothing."""
    d = tmp_path / "t9"
    (d / "q").mkdir(parents=True)
    comments = json.dumps(
        [
            _ev_comment(1, "~/t9/q/a", "NONE"),
            _ev_comment(2, "~/t9/q/a", "CONTRIBUTOR"),
            _ev_comment(3, "C:\\Users\\me\\t9\\q\\a", "COLLABORATOR"),
        ]
    )
    stdin = (
        "\0".join(
            [
                "git",
                "",
                "issue",
                '{"body": ""}',
                "pr",
                '[{"body": null}]',
                "issue-comments",
                comments,
                "pr-comments",
                "[]",
            ]
        )
        + "\0"
    )
    result = subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            str(h.ops / "coordinator_json.py"),
            "evidence-refs",
            "9",
            "10",
            str(h.home),
            str(d),
        ],
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [f"#9 留言 3\t{d}/q"]


@pytest.mark.parametrize(
    "call",
    [
        "printf '{\"a\": 1}' | cj get a",
        "json_str x",
        "board_set 806 開發中",
        "memory_check",
    ],
    ids=["cj", "json_str", "board_set", "memory_check"],
)
def test_lib_functions_without_find_python_say_what_is_missing(
    h: Harness, call: str
) -> None:
    """#806 AC-3: a shell that sourced coordinator_lib.sh and went on without find_python
    has an empty $python; cj ran a command named "" (": command not found", no reason:
    #350 and twice more). Now it names find_python and STOCK_PYTHON and fails; after
    find_python the same call works. Red on the lib before #806."""
    code = 'script_dir="$1"; shift; . "$script_dir/coordinator_lib.sh"; '
    result = h.run_bash(code + call, h.ops.as_posix(), STOCK_PYTHON="")
    assert result.returncode == 2, result.stdout + result.stderr
    assert "command not found" not in result.stderr
    assert "find_python" in result.stderr and "STOCK_PYTHON" in result.stderr
    # board_set stops before its first gh call (PR #831 review 3: the shared quota).
    assert h.calls("gh") == []
    if call.startswith(("printf", "json_str")):
        found = h.run_bash(
            code + f"find_python; {call}", h.ops.as_posix(), STOCK_PYTHON=""
        )
        assert found.returncode == 0, found.stderr
        assert found.stdout.strip() in ("1", '"x"')


_LIB = 'script_dir="$1"; shift; . "$script_dir/coordinator_lib.sh"; '


@pytest.mark.parametrize(
    ("checkout", "project"),
    [
        (
            "C:/Users/me/Desktop/taiwan-stock-research",
            "C-Users-me-Desktop-taiwan-stock-research",
        ),
        ("/Users/me/stock-lab", "Users-me-stock-lab"),
        ("/home/runner/work/stock-lab", "home-runner-work-stock-lab"),
    ],
    ids=["windows", "macos", "linux"],
)
def test_the_master_index_project_is_named_after_the_checkout_path(
    h: Harness, checkout: str, project: str
) -> None:
    """#937: the default project follows the host's management checkout, as the engine names
    it, instead of one machine's path written into the lib."""
    result = h.run_bash(_LIB + 'cbm_project_name "$1"', h.ops.as_posix(), checkout)
    assert result.returncode == 0, result.stderr
    assert result.stdout == project


def test_cbm_calls_refuse_an_empty_project_name(h: Harness) -> None:
    """#937 review: a project name that could not be derived fails every CLI call by name,
    rather than letting index_repository build a second, unnamed project."""
    result = h.run_bash(
        _LIB + 'cbm_project=""; cbm_call index_status "{}"; echo "rc=$? $cbm_error"',
        h.ops.as_posix(),
    )
    assert "rc=1 " in result.stdout and "STOCK_CBM_PROJECT" in result.stdout
    assert not (h.fake / "cbm_calls.log").exists()


def test_epoch_helpers_round_trip(h: Harness) -> None:
    """#937: GNU date (Git Bash, Linux) or BSD date (macOS) give the same text."""
    result = h.run_bash(
        _LIB + 'epoch_fmt 1795240800; epoch_fmt 1795240800 "%Y-%m-%d %H:%M"; '
        "iso_epoch 2026-11-21T06:00:00Z",
        h.ops.as_posix(),
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.split("\n")[:3] == [
        "2026-11-21T06:00:00Z",
        "2026-11-21 06:00",
        "1795240800",
    ]


def test_find_python_skips_a_python_older_than_3_12(h: Harness) -> None:
    """#937: macOS's /usr/bin/python3 is 3.9; an explicit one that old is refused by name."""
    old = h.root / "old-python"
    old.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    old.chmod(0o755)
    result = h.run_bash(
        _LIB + "find_python", h.ops.as_posix(), STOCK_PYTHON=old.as_posix()
    )
    assert result.returncode == 2
    assert "3.12" in result.stderr


def test_guard_dir_names_every_protected_path(h: Harness) -> None:
    other = h.root / "wt" / "task-253-other"
    closing = h.root / "wt" / "task-282-dryrun"
    for directory in (other, closing):
        directory.mkdir(parents=True)
        (directory / ".git").write_text("gitdir: x\n", encoding="utf-8")
    h.write(
        "git_worktrees.txt",
        f"worktree {h.repo.as_posix()}\n\nworktree {other.as_posix()}\n\n"
        f"worktree {closing.as_posix()}\n\n",
    )
    (h.home / "stock-lab-data" / "raw").mkdir(parents=True)
    protected = {
        "repo root": h.repo,
        "inside the repo": h.ops,
        "another worktree": other,
        "inside another worktree": other / "backend",
        "the worktree being closed": closing,
        "$HOME": h.home,
        "a parent of $HOME": h.root,
        "$STOCK_DATA_DIR": h.data,
        "under $STOCK_DATA_DIR": h.data / "logs",
        "$HOME/stock-lab-data": h.home / "stock-lab-data",
        "under a stock-lab-data": h.home / "stock-lab-data" / "raw",
        "a stock-lab-data elsewhere": h.root / "x" / "stock-lab-data",
    }
    for name, path in protected.items():
        assert path.resolve().is_relative_to(h.root.resolve()), name
        assert _guard(h, path.as_posix()), name
    # Roots cannot be sandbox stand-ins; guard_dir only reads them.
    assert _guard(h, "/")
    if os.name == "nt":
        assert _guard(h, "C:/") and _guard(h, "C:\\")
    allowed = h.root / "t282"
    allowed.mkdir()
    assert _guard(h, allowed.as_posix()) == ""
    # A worktree directory git no longer lists keeps its .git file until removed.
    gone = h.root / "wt" / "task-282-gone"
    gone.mkdir(parents=True)
    (gone / ".git").write_text("gitdir: x\n", encoding="utf-8")
    assert _guard(h, gone.as_posix())
    assert _guard(h, gone.as_posix(), "residual") == ""


# Run by _inner_pytest beside a copy of backend/tests/conftest.py: repositories in
# tmp_path as this file's Harness, test_worker_job and test_verify_tools build
# them (an empty .git directory, a .git file, a read-only git object file), one in a
# test that then skips; with INNER_KILL=1 a test exits the process before pytest's
# teardown, as a killed run does; with INNER_HOLD=<file> another keeps its repository
# until that file exists (#422).
INNER_TESTS = r"""
import os
import stat
import time

import pytest


def test_builds_repositories(tmp_path):
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    (tmp_path / "linked").mkdir()
    (tmp_path / "linked" / ".git").write_text("gitdir: x\n")
    obj = tmp_path / "work" / ".git" / "objects" / "ab" / "cdef"
    obj.parent.mkdir(parents=True)
    obj.write_text("x")
    os.chmod(obj, stat.S_IREAD)
    (tmp_path / "work" / "debug.txt").write_text("kept")
    assert os.environ["INNER_FAIL"] == "0"


def test_skips_after_building_one(tmp_path):
    (tmp_path / "project" / ".git").mkdir(parents=True)
    pytest.skip("skipped with a .git in its tmp_path")


def test_killed_after_building_one(tmp_path):
    if os.environ["INNER_KILL"] != "1":
        pytest.skip("not killed")
    (tmp_path / "project" / ".git").mkdir(parents=True)
    os._exit(3)


def test_holds_one_until_released(tmp_path):
    hold = os.environ["INNER_HOLD"]
    if not hold:
        pytest.skip("not held")
    (tmp_path / "project" / ".git").mkdir(parents=True)
    open(hold + ".ready", "w").close()
    deadline = time.monotonic() + 100
    while not os.path.exists(hold) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert os.path.exists(hold)
"""


def _inner_run(
    h: Harness,
    fail: bool,
    basetemp: str = "b",
    kill: bool = False,
    hold: Path | None = None,
) -> tuple[Path, list[str], dict[str, str]]:
    """The command and environment of a pytest run with --basetemp in an engineer's temp
    directory outside the worktree, as #272 and #270 had it (C:/v270/pt/b): returns that
    directory too. Runs with another BASETEMP name go to the same directory, as #279's
    t279/b1, bf did. Every run records itself in <sandbox>/runs, never in the real
    home (#422)."""
    inner = h.root / "inner"
    inner.mkdir(exist_ok=True)
    shutil.copyfile(Path(__file__).with_name("conftest.py"), inner / "conftest.py")
    (inner / "test_inner.py").write_text(INNER_TESTS, encoding="utf-8")
    temp = h.root / "t290"
    (temp / "tmp").mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("STOCK_")}
    env.update(
        TMPDIR=str(temp / "tmp"),
        TEMP=str(temp / "tmp"),
        TMP=str(temp / "tmp"),
        PYTEST_RUNS_DIR=str(h.root / "runs"),
        # An OS error text in a warning is in the console's code page otherwise.
        PYTHONIOENCODING="utf-8",
        INNER_FAIL="1" if fail else "0",
        INNER_KILL="1" if kill else "0",
        INNER_HOLD=str(hold) if hold else "",
    )
    command = [sys.executable, "-B", "-m", "pytest", "-p", "no:cacheprovider", "-q"]
    command += ["--rootdir", str(inner), "--confcutdir", str(inner)]
    command += ["--basetemp", str(temp / basetemp), str(inner)]
    if hold:
        command += ["-k", "holds_one"]
    return temp, command, env


def _inner_pytest(
    h: Harness, fail: bool, basetemp: str = "b", kill: bool = False
) -> tuple[Path, subprocess.CompletedProcess]:
    temp, command, env = _inner_run(h, fail, basetemp, kill)
    # cwd backend: the copied conftest imports app and worker, as under CI.
    result = subprocess.run(
        command,
        cwd=ROOT / "backend",
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    return temp, result


def test_a_green_pytest_run_leaves_no_repository_in_its_basetemp(h: Harness) -> None:
    """#290: the repositories tests build in tmp_path made close_task.sh refuse an
    engineer's temp directory holding the --basetemp. conftest.py removes the basetemp
    of a green run, so the directory passes guard_dir as it is."""
    temp, result = _inner_pytest(h, fail=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "1 passed, 3 skipped" in result.stdout
    assert not (temp / "b").exists(), _repositories(temp)
    assert _guard(h, temp.as_posix()) == ""


def _repositories(top: Path) -> list[str]:
    return sorted(p.relative_to(top).as_posix() for p in top.rglob(".git"))


def test_a_failed_run_then_a_green_run_on_another_basetemp_leave_no_repository(
    h: Harness,
) -> None:
    """#304: a failed run kept its basetemp with the repositories in it, and the green
    run that followed took another basetemp and never cleared it (#278's s/b, #279's
    t279/bf). The failed run keeps its debug files but no .git, so the directory
    passes guard_dir as it is."""
    temp, failed = _inner_pytest(h, fail=True, basetemp="b1")
    assert failed.returncode == 1, failed.stdout + failed.stderr
    temp, green = _inner_pytest(h, fail=False, basetemp="b2")
    assert green.returncode == 0, green.stdout + green.stderr
    assert _repositories(temp) == []
    assert not (temp / "b2").exists()
    [debug] = (temp / "b1").rglob("debug.txt")
    assert debug.read_text(encoding="utf-8") == "kept"
    assert (debug.parent.parent / "repo").is_dir()
    assert _guard(h, temp.as_posix()) == ""


def test_a_killed_pytest_run_leaves_only_the_repository_of_the_test_it_was_in(
    h: Harness,
) -> None:
    """#304: a run killed before pytest_sessionfinish (a command timeout) has deleted the
    repositories of every test that finished; that of the test it was in stays, and
    guard_dir is not loosened for a basetemp: it refuses the directory and names it."""
    temp, result = _inner_pytest(h, fail=True, kill=True)
    assert result.returncode == 3, result.stdout + result.stderr
    [left] = _repositories(temp)
    assert left.startswith("b/test_killed_after_building_on"), left
    reason = _guard(h, temp.as_posix())
    assert reason.startswith("裡面有 .git（") and "test_killed" in reason, reason


def test_the_next_run_removes_the_repository_of_a_run_that_was_killed(
    h: Harness,
) -> None:
    """#422: a killed run keeps the repository of the test it was in, and the next run on
    another basetemp never visited it (#386, #394, #392: t<issue>/ was refused by
    close_task.sh each time). Every run now removes what the dead ones left when it
    starts, the other files of their basetemp stay for debugging."""
    temp, killed = _inner_pytest(h, fail=True, basetemp="full2", kill=True)
    assert killed.returncode == 3, killed.stdout + killed.stderr
    [left] = _repositories(temp)
    assert left.startswith("full2/test_killed_after_building_on"), left
    temp, green = _inner_pytest(h, fail=False, basetemp="full3")
    assert green.returncode == 0, green.stdout + green.stderr
    assert _repositories(temp) == []
    assert "removed 1 .git left in" in green.stderr, green.stderr
    assert (temp / "full2").is_dir() and not (temp / "full3").exists()
    assert not list((h.root / "runs").iterdir())
    assert _guard(h, temp.as_posix()) == ""


# What #386, #394 and #392 each found in t<issue>/ (#422): the basetemp of a run that was
# killed and the directory of the test it was in, with an empty repository.
KILLED_RUNS = (
    ("t386", "tmp/full2", "test_close_task_deletes_nothin0"),
    ("t394", "pf", "test_close_task_refuses_an_ext4"),
    ("t392", "tmp/full3", "test_close_task_takes_a_failed0"),
)


def test_the_next_run_removes_the_repositories_left_in_the_three_task_directories(
    h: Harness,
) -> None:
    """#422: the leftovers of t386, t394 and t392 as the sessions recorded them (a record
    in the runs directory, a marker nobody holds any more): one later run in a fourth
    directory removes all three, and every task directory passes guard_dir as it is."""
    runs = h.root / "runs"
    runs.mkdir()
    for number, (issue, basetemp, test_dir) in enumerate(KILLED_RUNS):
        top = h.root / issue / basetemp
        (top / test_dir / "repo" / ".git").mkdir(parents=True)
        (top / test_dir / "repo" / "debug.txt").write_text("kept", encoding="utf-8")
        token = f"{number:032x}"
        (top / f".pytest-run-{token}").write_text("", encoding="utf-8")
        (runs / f"{token}.json").write_text(
            json.dumps({"basetemp": str(top)}), encoding="utf-8"
        )
        assert _guard(h, (h.root / issue).as_posix()).startswith("裡面有 .git（")
    temp, green = _inner_pytest(h, fail=False, basetemp="b1")
    assert green.returncode == 0, green.stdout + green.stderr
    for issue, basetemp, test_dir in KILLED_RUNS:
        top = h.root / issue
        assert _repositories(top) == [], issue
        assert _guard(h, top.as_posix()) == "", issue
        assert (top / basetemp / test_dir / "repo" / "debug.txt").read_text(
            encoding="utf-8"
        ) == "kept"
    assert not list(runs.iterdir())


def test_a_run_that_is_still_going_keeps_its_repository_when_another_run_starts(
    h: Harness,
) -> None:
    """#422: the lock on the marker tells a run that died from one that is only slow. A
    second run starting while the first is in a test must leave its repository alone, and
    both clear their records when they end."""
    release = h.root / "release"
    temp, command, env = _inner_run(h, fail=False, basetemp="going", hold=release)
    going = subprocess.Popen(
        command,
        cwd=ROOT / "backend",
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    try:
        ready = Path(f"{release}.ready")
        deadline = time.monotonic() + 100
        while not ready.exists() and going.poll() is None:
            assert time.monotonic() < deadline, "the first run never reached its test"
            time.sleep(0.1)
        assert ready.exists(), going.communicate()
        temp, other = _inner_pytest(h, fail=False, basetemp="other")
        assert other.returncode == 0, other.stdout + other.stderr
        assert "removed" not in other.stderr, other.stderr
        [kept] = _repositories(temp)
        assert kept.startswith("going/test_holds_one_until_releas"), kept
        assert len(list((h.root / "runs").glob("*.json"))) == 1
    finally:
        release.write_text("go", encoding="utf-8")
        try:
            out, err = going.communicate(timeout=100)
        except subprocess.TimeoutExpired:
            going.kill()
            out, err = going.communicate()
    assert going.returncode == 0, out + err
    assert _repositories(temp) == [] and not (temp / "going").exists()
    assert not list((h.root / "runs").iterdir())


def test_a_record_whose_basetemp_was_emptied_is_dropped_without_touching_it(
    h: Harness,
) -> None:
    """#422: nothing but the marker says a directory is still the basetemp of the
    session that was recorded. A directory that lost it (pytest emptied the basetemp for
    a new run, someone reused the path) keeps its repository; the record goes."""
    runs = h.root / "runs"
    runs.mkdir()
    reused = h.root / "t11" / "b"
    (reused / "work" / ".git").mkdir(parents=True)
    record = runs / f"{'a' * 32}.json"
    record.write_text(json.dumps({"basetemp": str(reused)}), encoding="utf-8")
    _, green = _inner_pytest(h, fail=False)
    assert green.returncode == 0, green.stdout + green.stderr
    assert (reused / "work" / ".git").is_dir()
    assert not record.exists()


def test_a_record_that_cannot_be_kept_does_not_change_the_result_of_the_run(
    h: Harness,
) -> None:
    """#422: the record is a convenience for the next run. With no directory to keep it
    in, the run only warns and ends as it would have, its own basetemp cleared."""
    (h.root / "runs").write_text(
        "a file where the directory should be", encoding="utf-8"
    )
    temp, green = _inner_pytest(h, fail=False)
    assert green.returncode == 0, green.stdout + green.stderr
    assert "this pytest run is not recorded" in green.stderr, green.stderr
    assert not (temp / "b").exists()


def test_a_failed_session_keeps_its_basetemp_without_a_repository(
    request, tmp_path: Path, capsys
) -> None:
    """#304: what no test's teardown reached (a module or session fixture's
    tmp_path_factory directory) loses its .git when the session ends unsuccessful;
    the rest of the basetemp stays for debugging."""
    basetemp = tmp_path / "basetemp"
    (basetemp / "fixture0" / "repo" / ".git").mkdir(parents=True)
    (basetemp / "fixture0" / "debug.txt").write_text("kept", encoding="utf-8")
    factory = SimpleNamespace(_basetemp=basetemp)
    session = SimpleNamespace(config=SimpleNamespace(_tmp_path_factory=factory))
    _conftest(request).pytest_sessionfinish(session, 1)
    assert _repositories(basetemp) == []
    assert (basetemp / "fixture0" / "repo").is_dir()
    assert (basetemp / "fixture0" / "debug.txt").read_text(encoding="utf-8") == "kept"
    assert "without its 1 .git (#304)" in capsys.readouterr().err


def test_dropping_repositories_does_not_follow_a_link(request, tmp_path: Path) -> None:
    """#304: the .git removal of a failed run does not enter a junction or symlink and
    deletes a .git that is a link as the link itself: what lies outside the basetemp
    stays as it was. Stand-ins under tmp_path only (#282)."""
    outside = tmp_path / "outside"
    (outside / ".git").mkdir(parents=True)
    (outside / "file.txt").write_text("k", encoding="utf-8")
    target = tmp_path / "target"
    target.mkdir()
    (target / "file.txt").write_text("k", encoding="utf-8")
    basetemp = tmp_path / "basetemp"
    (basetemp / "a" / ".git" / "objects").mkdir(parents=True)
    obj = basetemp / "a" / ".git" / "objects" / "cdef"
    obj.write_text("x", encoding="utf-8")
    obj.chmod(stat.S_IREAD)
    (basetemp / "b").mkdir()
    (basetemp / "b" / ".git").write_text("gitdir: x\n", encoding="utf-8")
    (basetemp / "c").mkdir()
    _link(outside, basetemp / "c" / "link")
    (basetemp / "d").mkdir()
    _link(target, basetemp / "d" / ".git")
    (basetemp / "a" / "debug.txt").write_text("kept", encoding="utf-8")

    failures: list = []
    assert _conftest(request)._drop_repositories(basetemp, failures) == 3
    assert failures == []
    # Path.rglob enters a junction, so the deleted paths are named one by one.
    for gone in ("a", "b", "d"):
        assert not os.path.lexists(basetemp / gone / ".git"), gone
    assert (basetemp / "a" / "debug.txt").read_text(encoding="utf-8") == "kept"
    assert (outside / ".git").is_dir() and (outside / "file.txt").is_file()
    assert (target / "file.txt").read_text(encoding="utf-8") == "k"
    link = basetemp / "c" / "link"
    assert (link / ".git").is_dir()
    if link.is_junction():
        os.rmdir(link)
    else:
        link.unlink()


def _conftest(request):
    """backend/tests/conftest.py as pytest loaded it for this run."""
    here = Path(__file__).with_name("conftest.py").resolve()
    return next(
        plugin
        for plugin in request.config.pluginmanager.get_plugins()
        if getattr(plugin, "__file__", None) and Path(plugin.__file__).resolve() == here
    )


def test_basetemp_cleanup_does_not_chmod_a_link(
    request, tmp_path: Path, monkeypatch
) -> None:
    """#290 review L2: the retry after a failed delete makes the path writable, but never
    through a link (a junction on Windows, a symlink elsewhere): chmod would reach its
    target outside the basetemp."""
    target = tmp_path / "outside"
    target.mkdir()
    link = tmp_path / "basetemp" / "link"
    link.parent.mkdir()
    _link(target, link)
    chmods: list[str] = []
    monkeypatch.setattr(os, "chmod", lambda path, *a, **k: chmods.append(str(path)))

    def delete_fails(path):
        raise PermissionError(path)

    failures: list = []
    _conftest(request)._retry_writable(delete_fails, str(link), failures)
    assert chmods == [] and [str(p) for p, _ in failures] == [str(link)]
    monkeypatch.undo()
    if link.is_junction():
        os.rmdir(link)
    else:
        link.unlink()
    assert target.is_dir()


@pytest.mark.skipif(
    os.name == "nt",
    reason="os.chmod follows a symlink on POSIX; Windows' Python 3.12 does not, and an "
    "unprivileged Windows user cannot make the read-only directory below",
)
def test_a_green_run_leaves_a_symlink_target_outside_the_basetemp_as_it_was(
    request, tmp_path: Path
) -> None:
    """#290 review L2 on a real tree: the symlink in a directory rmtree cannot write to
    fails to unlink and goes to the retry, which must not chmod its target."""
    target = tmp_path / "outside.txt"
    target.write_text("k", encoding="utf-8")
    target.chmod(0o644)
    sub = tmp_path / "basetemp" / "sub"
    sub.mkdir(parents=True)
    (sub / "link").symlink_to(target)
    sub.chmod(0o500)
    factory = SimpleNamespace(_basetemp=sub.parent)
    session = SimpleNamespace(config=SimpleNamespace(_tmp_path_factory=factory))
    try:
        _conftest(request).pytest_sessionfinish(session, 0)
    finally:
        sub.chmod(0o700)
    assert stat.S_IMODE(target.stat().st_mode) == 0o644
    assert target.read_text(encoding="utf-8") == "k"


@pytest.mark.parametrize(
    "state", ["dirty", "unmerged-commit", "busy-agent", "own-terminal"]
)
def test_close_task_deletes_nothing_when_the_worktree_is_in_use(
    close: Harness, state: str
) -> None:
    env = {}
    if state == "dirty":
        close.write("git_status.txt", " M backend/app/api.py\n")
    elif state == "unmerged-commit":
        close.write("git_ancestor_exit", "1")
    elif state == "busy-agent":
        close.answer("orca_terminal_wait", {"ok": False, "error": {"code": "timeout"}})
    else:
        env["ORCA_TERMINAL_HANDLE"] = "term_shell"
    result = close.close_task(close.extra, **env)
    assert result.returncode == 1, result.stdout + result.stderr
    _assert_nothing_deleted(close)


def test_close_task_takes_a_branch_orca_already_deleted_as_done(close: Harness) -> None:
    """#290: show-ref saw the branch, orca worktree rm deleted it, branch -D said "not
    found": the branch is gone, so the extra dirs and the board still follow."""
    close.write("git_branch_gone_at_delete", "")
    result = close.close_task(close.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    steps = line["steps"]
    assert "branch_already_gone" in steps and "branch_deleted" not in steps
    assert steps.index("branch_already_gone") < steps.index(
        f"extra_removed:{close.extra.as_posix()}"
    )
    assert "task/282-dryrun" not in close.branches() and not close.extra.exists()
    assert line["board"] == "完成"
    assert any("updateProjectV2" in c and "o=OPT-DONE" in c for c in close.calls("gh"))


@pytest.mark.parametrize("state", ["in-use", "unreadable"])
def test_close_task_stops_when_the_branch_cannot_be_deleted(
    close: Harness, state: str
) -> None:
    """#290: a branch that is still there after branch -D (checked out elsewhere) is a
    failed step: exit 3, the extra dirs stay and the board is not set to 完成. So is one
    show-ref then cannot read (128): only its 1 means the branch is gone (review L1)."""
    close.write("git_branch_in_use", "")
    if state == "unreadable":
        close.write("git_unreadable_after_delete", "")
    result = close.close_task(close.extra)
    assert result.returncode == 3, result.stdout + result.stderr
    line = _json_line(result)
    assert line["error"] == "刪本地 branch 失敗：task/282-dryrun"
    assert not [s for s in line["steps"] if s.startswith(("branch_", "extra_"))]
    assert line["board"] == ""
    assert not [c for c in close.calls("gh") if "updateProjectV2" in c]
    assert "task/282-dryrun" in close.branches()
    assert (close.extra / "deps" / "a.txt").is_file()


def test_close_task_stops_when_a_tab_is_still_there(close: Harness) -> None:
    """#1761: the closed tab is read back; still listed, the worktree stays."""
    close.write("close_ignored", "")
    result = close.close_task(close.extra)
    assert result.returncode == 3, result.stdout + result.stderr
    assert (
        "terminal close 失敗，或關了以後還在：term_agent" in _json_line(result)["error"]
    )
    assert close.wt.exists() and close.extra.exists()


def test_close_task_takes_a_terminal_closed_with_its_tab(close: Harness) -> None:
    """Two terminals in one tab: the first close takes both, and that is no failure."""
    path = close.fake / "orca_terminal_list.json"
    doc = json.loads(path.read_text("utf-8"))
    for row in doc["result"]["terminals"][:2]:
        row["tabId"] = "tab-1"
    path.write_text(json.dumps(doc), "utf-8")
    result = close.close_task(close.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    closed = [c for c in close.calls("orca") if c.startswith("terminal close")]
    assert closed == ["terminal close --terminal term_agent --tab --json"]
