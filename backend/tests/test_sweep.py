"""tools/ops/sweep.sh: the host sweep (#941) and the packing of evidence/<n>/ (#1440).

Moved out of test_coordinator_scripts.py unchanged (#1758), so CI can run them in another
backend shard (tools/ci/suite_split.py). The harness and its fakes stay there.
"""

# The fixtures (close, dispatch, docker, evidence, h, held, swept)
# come from test_coordinator_scripts; pytest hands them over by parameter name, which ruff
# reads as a redefinition.
# ruff: noqa: F811

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from test_coordinator_scripts import (  # noqa: F401  (the fixtures)
    BASH,
    DAY,
    PROD,
    ROOT,
    SHA,
    S_ENG,
    S_HANDOVER,
    S_OTHER,
    S_SELF,
    Harness,
    _age,
    _docker_left,
    _docker_names,
    _docker_settings,
    _issue,
    _json_line,
    _link,
    _promise,
    _promise_kept,
    _set_docker,
    _sweep,
    _task_file,
    close,
    dispatch,
    docker,
    evidence,
    h,
    held,
    swept,
)

pytestmark = pytest.mark.skipif(BASH is None, reason="bash is required")


def test_sweep_removes_only_what_closed_tasks_without_a_worktree_left(
    swept: Harness,
) -> None:
    """AC-3 (#941): t100's directory and Docker resources go; t200 (worktree), t300 (open),
    t400 (unreadable) stay; t500 (a .git inside) and t600 (the data directory) are refused;
    the production and research volumes, the release checkout, stock-lab-data, evidence and
    names that are not t<digits> are not touched."""
    home = swept.home
    # The data directory has its logs/ (no commitments file: no commitment).
    (home / "t600" / "logs").mkdir()
    result, line = _sweep(swept, STOCK_DATA_DIR=(home / "t600").as_posix())
    steps = line["steps"]
    assert line["error"] is None
    assert f"sweep_removed:dir:{(home / 't100').as_posix()}" in steps
    assert not (home / "t100").exists()
    assert f"sweep_kept:dir:{(home / 't200').as_posix()}:worktree" in steps
    assert f"sweep_kept:dir:{(home / 't300').as_posix()}:open" in steps
    assert f"sweep_kept:dir:{(home / 't400').as_posix()}:issue_unreadable" in steps
    refused = [s for s in steps if s.startswith("sweep_skipped:dir:")]
    assert [s.split(":")[2].rsplit("/", 1)[1] for s in refused] == ["t500", "t600"]
    for n in (200, 300, 400, 500, 600):
        assert (home / f"t{n}" / "b1" / "x.txt").is_file(), n
    for name in ("stock-lab-data", "stock-lab-release", "t12x", "evidence"):
        assert (home / name / "keep.txt").is_file(), name
    assert [s for s in steps if s.startswith("docker_removed:")] == [
        "docker_removed:container:t100-a-backend-1",
        "docker_removed:image:t100-a-backend:latest",
        "docker_removed:image:stock-lab-backend:t100",
        "docker_removed:volume:t100-a_stock-data",
        "docker_removed:network:t100-a_default",
    ]
    assert "sweep_kept:docker:200:worktree" in steps
    assert "sweep_kept:docker:300:open" in steps
    assert "sweep_kept:docker:400:issue_unreadable" in steps
    assert _docker_left(swept, "volumes") == [
        "t200_stock-data",
        "t400_cache",
        "stock-lab_stock-data",
        "stock-lab-research",
    ]
    assert _docker_left(swept, "images") == [
        "t300-a-backend:latest",
        "stock-lab-backend:v1.2.76",
        "stock-lab-web:v1.2.76",
        "python:3.12-slim",
        "<none>:<none>",
    ]
    assert _docker_left(swept, "containers") == ["t300-a-backend-1"] + _docker_names(
        PROD
    )
    # t200 has resources and a worktree: a Docker task in progress, so no prune.
    assert steps[-1] == "docker_prune_skipped:other_docker_tasks:200"
    # One state read per Issue, for the directory and the Docker resources alike.
    assert sorted(c.split("/")[-1] for c in swept.calls("gh")) == [
        "100",
        "300",
        "400",
        "500",
        "600",
    ]
    assert not [
        c for c in swept.calls("docker") if "volume prune" in c or "system" in c
    ]


def test_sweep_prunes_while_only_production_runs(swept: Harness) -> None:
    """AC-1/AC-3 (#941): with no task's Docker work left and only production running, the
    sweep ends with the prune; --no-prune (close_task.sh's) leaves it out."""
    swept.write(
        "git_worktrees.txt", f"worktree {swept.repo.as_posix()}\nHEAD {SHA}\n\n"
    )
    _issue(swept, 400, "closed")
    _issue(swept, 200, "closed")
    _issue(swept, 300, "closed")
    _, line = _sweep(swept, "--no-prune")
    assert line["steps"][-1] == "docker_prune_skipped:not_requested"
    assert not [c for c in swept.calls("docker") if "prune" in c]
    _, line = _sweep(swept)
    assert line["steps"][-2:] == ["docker_pruned:images", "docker_pruned:build_cache"]
    assert _docker_left(swept, "volumes") == [
        "stock-lab_stock-data",
        "stock-lab-research",
    ]


# --- another project's things of the same number (#1948) ---------------------------------
OTHER_REPO = "repo-other"


def _shared_names(h: Harness) -> None:
    """Issue 2 is closed here and has no worktree of ours: ~/t2 and Docker resources named
    for it, which used to be all the sweep asked before it deleted them."""
    (h.home / "t2" / "b1").mkdir(parents=True)
    (h.home / "t2" / "b1" / "x.txt").write_text("x", encoding="utf-8")
    _issue(h, 2, "closed")
    _set_docker(
        h,
        containers=[("task-2-db-1", "exited", "postgres:16", "task-2_data", "")],
        images=["task-2-api:latest", "app:t2"],
        volumes=["task-2_data"],
        networks=["task-2_default"],
    )


def _assert_shared_names_kept(h: Harness, steps: list[str], why: str) -> None:
    assert f"sweep_kept:dir:{(h.home / 't2').as_posix()}:{why}" in steps, steps
    assert f"sweep_kept:docker:2:{why}" in steps
    assert (h.home / "t2" / "b1" / "x.txt").is_file()
    assert _docker_left(h, "containers") == ["task-2-db-1"]
    assert _docker_left(h, "images") == ["task-2-api:latest", "app:t2"]
    assert _docker_left(h, "volumes") == ["task-2_data"]
    assert _docker_left(h, "networks") == ["task-2_default"]


@pytest.mark.parametrize(
    ("folder", "branch"),
    [
        ("task-2-dev", "task/2-dev"),
        ("task-2-dev", ""),  # detached
        ("escolar", "task/2-dev"),
        ("task-2", ""),  # no slug, detached (PR #1949 review 3)
        ("task-9-x", "task/2"),  # the two name different Issues: both stay
    ],
)
def test_sweep_keeps_what_another_projects_worktree_may_own(
    h: Harness, folder: str, branch: str
) -> None:
    """#1948 AC-1: Issue 2 is closed here, but another repo has a worktree of its own 2:
    ~/t2 and the Docker resources stay, and the step says whose worktree it is."""
    _shared_names(h)
    path = (h.root / "other" / folder).as_posix()
    h.orca_worktrees((OTHER_REPO, path, branch))
    _, line = _sweep(h)
    _assert_shared_names_kept(h, line["steps"], f"other_project:{path}")


@pytest.mark.parametrize(
    "how",
    [
        "fails",
        "not_json",
        "truncated",
        "no_own",
        "host_omitted",
        "no_repo",
        "repo_fails",
    ],
)
def test_sweep_keeps_every_tasks_things_when_orca_cannot_be_read(
    h: Harness, how: str
) -> None:
    """#1948 AC-2: no list, or one that is not whole, says nothing of the other projects."""
    _shared_names(h)
    listing = json.loads((h.fake / "orca_worktree_list.json").read_text("utf-8"))
    if how == "fails":
        h.answer("orca_worktree_list", {"ok": False, "error": {"code": "x"}})
    elif how == "not_json":
        h.write("orca_worktree_list.json", "Orca is not running")
    elif how == "truncated":
        listing["result"]["truncated"] = True
        h.answer("orca_worktree_list", listing)
    elif how == "no_own":
        listing["result"]["worktrees"] = []
        h.answer("orca_worktree_list", listing)
    elif how == "host_omitted":
        listing["result"]["hostScope"] = {"hostIds": [], "omittedHostIds": ["local"]}
        h.answer("orca_worktree_list", listing)
    elif how == "no_repo":
        h.answer("orca_repo_list", {"ok": True, "result": {"repos": []}})
    else:
        h.answer("orca_repo_list", {"ok": False, "error": {"code": "x"}})
    _, line = _sweep(h)
    _assert_shared_names_kept(h, line["steps"], "other_projects_unreadable")


def test_sweep_still_deletes_what_no_other_project_uses(h: Harness) -> None:
    """#1948 AC-2: another project with worktrees of other numbers holds nothing of 2, whose
    task file is this project's; Orca is asked once for the directory and Docker."""
    _shared_names(h)
    h.orca_worktrees(
        (OTHER_REPO, "/x/other", "master"),
        (OTHER_REPO, "/x/task-20-a", "task/20-a"),
    )
    _task_file(h, 2).write_text(
        "Issue：https://github.com/yicheng0608/stock-lab/issues/2 ，另見 "
        "https://github.com/YiCheng0608/workflow/issues/20\n",
        encoding="utf-8",
    )
    _, line = _sweep(h)
    assert f"sweep_removed:dir:{(h.home / 't2').as_posix()}" in line["steps"]
    assert not (h.home / "t2").exists()
    for kind in ("containers", "images", "volumes", "networks"):
        assert _docker_left(h, kind) == [], kind
    asked = [c for c in h.calls("orca") if c.startswith("worktree list")]
    assert len(asked) == 1


# --- only with evidence that it is this project's (#1973) ---------------------------------
OURS_2 = "https://github.com/YiCheng0608/stock-lab/issues/2"
OTHERS_2 = "https://github.com/YiCheng0608/workflow/issues/2"


def test_sweep_keeps_a_directory_nothing_says_is_ours(h: Harness) -> None:
    """#1973 AC-1, 2026-12-29: Issue 5 of this project was closed long ago, and ~/t5 was the
    directory of another project's parent Issue 5: no worktree of any 5, no task/ in it. It
    was deleted. Now it stays, with the reason."""
    d = h.home / "t5"
    (d / "notes").mkdir(parents=True)
    (d / "notes" / "plan.md").write_text("x", encoding="utf-8")
    _issue(h, 5, "closed")
    h.orca_worktrees((OTHER_REPO, "/x/task-6-a", "task/6-a"))
    _, line = _sweep(h)
    assert (d / "notes" / "plan.md").is_file()
    assert f"sweep_kept:dir:{d.as_posix()}:no_task_file" in line["steps"]


@pytest.mark.parametrize(
    ("files", "why"),
    [
        ({"task.md": OURS_2}, None),
        ({"task.md": OURS_2.replace("issues", "pull")}, None),
        ({"task.md": OTHERS_2}, "other_project:YiCheng0608/workflow"),
        (
            {"task.md": OTHERS_2.replace("issues", "pull")},
            "other_project:YiCheng0608/workflow",
        ),
        ({"a.md": OURS_2, "b.md": OTHERS_2}, "both_projects:YiCheng0608/workflow"),
        ({"a.md": f"{OTHERS_2} {OURS_2}"}, "both_projects:YiCheng0608/workflow"),
        ({"task.md": f"{OURS_2}0 #2 stock-lab"}, "no_task_link"),
        ({"task.txt": OURS_2}, "no_task_file"),
        ({}, "no_task_file"),
        (None, "no_task_file"),
        ("unreadable", "task_file_unreadable"),
    ],
    ids=[
        "ours",
        "our-pr",
        "other",
        "other-pr",
        "both",
        "both-in-one",
        "no-link",
        "no-md",
        "empty-task",
        "no-task",
        "unreadable",
    ],
)
def test_sweep_deletes_only_what_the_task_file_says_is_ours(
    h: Harness, files: dict | str | None, why: str | None
) -> None:
    """#1973 AC-2, AC-3: the task file's links decide for ~/t<n> and the Docker resources
    alike: only this project's Issue or PR and no other's lets them go."""
    _shared_names(h)
    task = h.home / "t2" / "task"
    if files == "unreadable":
        (task / "task.md").mkdir(parents=True)
    elif isinstance(files, dict):
        task.mkdir()
        for name, text in files.items():
            (task / name).write_text(text, encoding="utf-8")
    _, line = _sweep(h)
    if why:
        _assert_shared_names_kept(h, line["steps"], why)
        return
    assert f"sweep_removed:dir:{(h.home / 't2').as_posix()}" in line["steps"]
    assert not (h.home / "t2").exists()
    # Judged before the directory went: Docker's are gone in the same run.
    for kind in ("containers", "images", "volumes", "networks"):
        assert _docker_left(h, kind) == [], kind


def test_an_image_named_for_two_tasks_goes_only_when_both_are_ours(h: Harness) -> None:
    """#1973 AC-3: a repository of task 9 with a tag of 2: 2 is ours, nothing says 9 is, so
    the image stays, as disk_guard.py keeps it; with 9's task file it goes."""
    _task_file(h, 2)
    _issue(h, 2, "closed")
    _issue(h, 9, "open")
    _set_docker(h, images=["task-9-api:t2", "app:t2"])
    _, line = _sweep(h)
    assert "docker_kept:image:task-9-api:t2:no_task_file" in line["steps"]
    assert _docker_left(h, "images") == ["task-9-api:t2"]
    _task_file(h, 2)
    _task_file(h, 9)
    _, line = _sweep(h)
    assert _docker_left(h, "images") == []


def test_sweep_records_what_a_deleted_directory_held(h: Harness) -> None:
    """#1973 AC-4: the first level's names and bytes, a directory's with what is under it,
    are a step before the delete; a link is not followed."""
    _task_file(h, 2).write_text(OURS_2, encoding="utf-8")
    d = h.home / "t2"
    (d / "out" / "deep").mkdir(parents=True)
    (d / "out" / "deep" / "a.bin").write_bytes(b"x" * 300)
    (d / "out" / "b.bin").write_bytes(b"x" * 20)
    (d / "報告 1.md").write_bytes(b"x" * 7)
    big = h.root / "big"
    big.mkdir()
    (big / "f").write_bytes(b"x" * 5000)
    _link(big, d / "link")
    _issue(h, 2, "closed")
    _, line = _sweep(h)
    head = f"sweep_contents:dir:{d.as_posix()}:"
    at = next(i for i, s in enumerate(line["steps"]) if s.startswith(head))
    assert line["steps"].index(f"sweep_removed:dir:{d.as_posix()}") > at
    held = {x["name"]: x["bytes"] for x in json.loads(line["steps"][at][len(head) :])}
    assert held.pop("link") < 5000
    assert held == {"out/": 320, "task/": len(OURS_2), "報告 1.md": 7}
    assert not d.exists() and (big / "f").is_file()


def test_sweep_dry_run_judges_and_deletes_nothing(swept: Harness) -> None:
    """#1973 AC-5: --dry-run says what would go and why the rest stays, and changes no file,
    no Docker resource, scratchpad or evidence."""
    dirs = _scratch_dirs(swept)
    (swept.data / "evidence" / "100").mkdir(parents=True)
    before = sorted(p.as_posix() for p in swept.home.rglob("*"))
    data = sorted(p.as_posix() for p in swept.data.rglob("*"))
    kinds = ("containers", "images", "volumes", "networks")
    docker_before = {kind: _docker_left(swept, kind) for kind in kinds}
    _, line = _sweep(swept, "--dry-run")
    steps = line["steps"]
    assert f"sweep_would_remove:dir:{(swept.home / 't100').as_posix()}" in steps
    assert f"sweep_kept:dir:{(swept.home / 't200').as_posix()}:worktree" in steps
    assert [s for s in steps if s.startswith("docker_")] == [
        "docker_would_remove:container:t100-a-backend-1",
        "docker_would_remove:image:t100-a-backend:latest",
        "docker_would_remove:image:stock-lab-backend:t100",
        "docker_would_remove:volume:t100-a_stock-data",
        "docker_would_remove:network:t100-a_default",
    ]
    assert steps[-1] == "dry_run:only_dirs_and_docker"
    assert not [s for s in steps if "removed:" in s]
    assert sorted(p.as_posix() for p in swept.home.rglob("*")) == before
    assert sorted(p.as_posix() for p in swept.data.rglob("*")) == data
    assert {kind: _docker_left(swept, kind) for kind in kinds} == docker_before
    assert all(d.exists() for d in dirs.values())
    words = {" ".join(c.split()[:2]) for c in swept.calls("docker")}
    assert words <= {"ps -a", "images --format", "volume ls", "network ls"}, words


def test_sweep_keeps_another_projects_directory_after_its_worktree_is_gone(
    h: Harness,
) -> None:
    """#1948: the other project's worktree is removed, its ~/t2 is not yet: the task file
    in it links that project's Issue 2, so it and the Docker resources stay."""
    _shared_names(h)
    task = _task_file(h, 2, "YiCheng0608/workflow")
    _, line = _sweep(h)
    _assert_shared_names_kept(h, line["steps"], "other_project:YiCheng0608/workflow")
    # A task file that cannot be read (here a directory of that name) keeps it too.
    task.unlink()
    task.mkdir()
    _, line = _sweep(h)
    _assert_shared_names_kept(h, line["steps"], "task_file_unreadable")


@pytest.mark.parametrize("how", ["no_permission", "link_loop"])
def test_sweep_keeps_docker_when_the_directory_cannot_be_looked_into(
    h: Harness, how: str
) -> None:
    """PR #1949 review 2: ~/t2 that cannot be entered may hold another project's task file:
    its Docker resources stay. Only a task/ that is not there says there is none."""
    _shared_names(h)
    d = h.home / "t2"
    if how == "link_loop":
        shutil.rmtree(d)
        d.symlink_to(d)
    else:
        if os.geteuid() == 0:
            pytest.skip("root enters any directory")
        d.chmod(0)
    try:
        _, line = _sweep(h)
    finally:
        if how == "no_permission":
            d.chmod(0o755)
    assert "sweep_kept:docker:2:task_file_unreadable" in line["steps"], line["steps"]
    assert f"sweep_kept:dir:{d.as_posix()}:task_file_unreadable" in line["steps"]
    assert _docker_left(h, "volumes") == ["task-2_data"]


def test_a_worktree_row_without_a_repo_is_ours_only_by_its_path(h: Harness) -> None:
    """#1948: Orca rows that name no repo: one of `git worktree list` is this project's,
    any other may be another's and holds its number."""
    _shared_names(h)
    own = {"path": h.repo.as_posix(), "branch": "refs/heads/master"}
    rows = [own, {"path": "/x/task-2-dev", "branch": "refs/heads/task/2-dev"}]
    h.answer("orca_worktree_list", {"ok": True, "result": {"worktrees": rows}})
    _, line = _sweep(h)
    _assert_shared_names_kept(h, line["steps"], "other_project:/x/task-2-dev")
    _task_file(h, 2)
    h.answer("orca_worktree_list", {"ok": True, "result": {"worktrees": [own]}})
    _, line = _sweep(h)
    assert not (h.home / "t2").exists() and _docker_left(h, "volumes") == []


def _scratch_dirs(h: Harness) -> dict[str, Path]:
    claude = h.temp / "claude"
    dirs = {
        "old": claude / "hash-a" / S_ENG,
        "recent": claude / "hash-a" / S_HANDOVER,
        "own": claude / "-Users-me-stock-lab" / S_SELF,
        "touched": claude / "-Users-me-stock-lab" / S_OTHER,
        "not-uuid": claude / "hash-a" / "notes",
    }
    for d in dirs.values():
        (d / "scratchpad").mkdir(parents=True)
        (d / "scratchpad" / "a.txt").write_text("a", encoding="utf-8")
    for name in ("old", "own", "touched", "not-uuid"):
        _age(dirs[name], 8)
    # A file written yesterday keeps a session whose directories are older.
    os.utime(dirs["touched"] / "scratchpad" / "a.txt", (time.time() - DAY,) * 2)
    _age(dirs["recent"], 6)
    return dirs


def test_sweep_removes_scratchpads_untouched_for_seven_days_but_its_own(
    h: Harness,
) -> None:
    """AC-3 (#941): a session directory with nothing changed for 7 days goes; one changed
    within them (the directory or a file in it), this session's own, and a directory whose
    name is no session id stay."""
    dirs = _scratch_dirs(h)
    _, line = _sweep(h)
    steps = line["steps"]
    assert f"scratchpad_removed:{dirs['old'].as_posix()}" in steps
    assert f"scratchpad_skipped:own_session:{dirs['own'].as_posix()}" in steps
    assert "scratchpad_recent:2" in steps
    assert not dirs["old"].exists()
    for name in ("recent", "own", "touched", "not-uuid"):
        assert (dirs[name] / "scratchpad" / "a.txt").is_file(), name


def test_sweep_without_its_own_session_id_deletes_no_scratchpad(h: Harness) -> None:
    """AC-3 (#941): outside Claude Code (no CLAUDE_CODE_SESSION_ID) its own directory cannot
    be told apart, so none is deleted."""
    dirs = _scratch_dirs(h)
    _, line = _sweep(h, CLAUDE_CODE_SESSION_ID="")
    assert "scratchpad_skipped:no_own_session_id" in line["steps"]
    assert all(d.exists() for d in dirs.values())


def test_sweep_does_not_follow_a_scratchpad_that_is_a_link(h: Harness) -> None:
    """AC-3 (#941): an old session directory that is a link is unlinked; what it points to
    (here a stand-in for the data directory) stays."""
    target = h.data / "keep"
    target.mkdir(parents=True)
    (target / "k.txt").write_text("k", encoding="utf-8")
    link = h.temp / "claude" / "hash-a" / S_ENG
    link.parent.mkdir(parents=True)
    _link(target, link)
    _age(link, 8)
    _, line = _sweep(h)
    assert f"scratchpad_removed:{link.as_posix()}" in line["steps"]
    assert not link.exists() and not link.is_symlink()
    assert (target / "k.txt").is_file()


def test_sweep_removes_trivy_temp_dirs_older_than_a_day(h: Harness) -> None:
    """AC-3 (#941): docker scout's trivy-* in TEMP go after a day untouched; a newer one and
    other names in TEMP stay."""
    for name in ("trivy-old", "trivy-new", "other-old"):
        (h.temp / name / "db").mkdir(parents=True)
        (h.temp / name / "db" / "f").write_text("f", encoding="utf-8")
    (h.temp / "trivy-file").write_text("f", encoding="utf-8")
    for name in ("trivy-old", "other-old", "trivy-file"):
        _age(h.temp / name, 2)
    _, line = _sweep(h)
    steps = line["steps"]
    assert f"trivy_removed:{(h.temp / 'trivy-old').as_posix()}" in steps
    assert f"trivy_removed:{(h.temp / 'trivy-file').as_posix()}" in steps
    assert f"trivy_recent:{(h.temp / 'trivy-new').as_posix()}" in steps
    assert not (h.temp / "trivy-old").exists()
    assert (h.temp / "trivy-new" / "db" / "f").is_file()
    assert (h.temp / "other-old" / "db" / "f").is_file()


def test_sweep_without_docker_still_sweeps_the_directories(h: Harness) -> None:
    """#941: no docker answers: one docker_skipped step, no prune, the rest goes on."""
    (h.home / "t100").mkdir()
    _issue(h, 100, "closed")
    h.write("docker_down", "")
    _, line = _sweep(h)
    assert "docker_skipped:daemon_unreachable" in line["steps"]
    assert not (h.home / "t100").exists()
    assert not [c for c in h.calls("docker") if "prune" in c]


def test_sweep_keeps_what_a_commitment_not_kept_yet_holds(held: Harness) -> None:
    """PR #942 review M1: a commitment not kept yet holds its Issue's things and those of
    the t<n>/task-<n> its text names; once kept (commit.sh done) they go."""
    _, line = _sweep(held)
    steps = line["steps"]
    for n in (100, 700):
        assert f"sweep_kept:dir:{(held.home / f't{n}').as_posix()}:commitment" in steps
        assert f"sweep_kept:docker:{n}:commitment" in steps
        assert (held.home / f"t{n}" / "b1").is_dir()
    assert _docker_left(held, "volumes") == ["task-100_research", "t700_stock-data"]
    # A commitment holds without reading the Issue.
    assert held.calls("gh") == []
    _promise_kept(held, "c1")
    _promise_kept(held, "c2")
    _, line = _sweep(held)
    for n in (100, 700):
        assert f"sweep_removed:dir:{(held.home / f't{n}').as_posix()}" in line["steps"]
        assert not (held.home / f"t{n}").exists()
    assert _docker_left(held, "volumes") == []


def test_sweep_keeps_the_dir_a_commitment_names_whatever_the_prefixes(
    held: Harness,
) -> None:
    """PR #1506 review: ~/t<n> is dispatch.sh's name, not a task_prefixes one; with prefixes
    that leave t out, a commitment of another Issue naming t<n> still holds n, and its
    directory stays."""
    _docker_settings(held, {"task_prefixes": ["task-"]})
    _promise(held, "c3", 1456, "結案先不清 ~/t100，留給 #1456 對照")
    _, line = _sweep(held)
    steps = line["steps"]
    assert f"sweep_kept:dir:{(held.home / 't100').as_posix()}:commitment" in steps
    assert (held.home / "t100" / "b1").is_dir()
    # task-100_research is a resource of task 100 under ["task-"]; held too.
    assert "sweep_kept:docker:100:commitment" in steps
    assert _docker_left(held, "volumes") == ["task-100_research", "t700_stock-data"]


@pytest.mark.parametrize("how", ["bad-line", "no-logs", "no-data-dir"])
def test_sweep_keeps_every_task_when_the_commitments_cannot_be_read(
    held: Harness, how: str
) -> None:
    """PR #942 review M1: a commitments file with a line that cannot be read, a data
    directory without logs/, or no data directory: one commitments_unreadable step, and
    nothing of any task goes (it may be the line that holds it)."""
    env = {}
    if how == "bad-line":
        with (held.data / "logs" / "commitments.jsonl").open("a") as out:
            out.write("{not json\n")
    elif how == "no-logs":
        env["STOCK_DATA_DIR"] = (held.root / "data-elsewhere").as_posix()
        (held.root / "data-elsewhere").mkdir()
    else:
        env["STOCK_DATA_DIR"] = (held.root / "no-such-data").as_posix()
    _issue(held, 300, "closed")
    (held.home / "t300").mkdir()
    _, line = _sweep(held, **env)
    steps = line["steps"]
    assert "sweep_skipped:commitments_unreadable" in steps
    for n in (100, 300, 700):
        assert (
            f"sweep_kept:dir:{(held.home / f't{n}').as_posix()}:commitments_unreadable"
            in steps
        )
        assert (held.home / f"t{n}").is_dir()
    assert "sweep_kept:docker:100:commitments_unreadable" in steps
    assert _docker_left(held, "volumes") == ["task-100_research", "t700_stock-data"]


def _evidence_tree(path: Path) -> dict[str, tuple]:
    out = {}
    for p in sorted(path.rglob("*")):
        rel = p.relative_to(path).as_posix()
        if p.is_symlink():
            out[rel] = ("link", os.readlink(p))
        elif p.is_dir():
            out[rel] = ("dir",)
        else:
            out[rel] = ("file", p.read_bytes())
    return out


def _unpacked(h: Harness, archive: Path) -> dict[str, tuple]:
    """The archive through the fake zstd (a plain tar), unpacked into the sandbox."""
    out = h.root / f"unpacked-{archive.name}"
    out.mkdir()
    subprocess.run(["tar", "-xf", str(archive), "-C", str(out)], check=True)
    (top,) = out.iterdir()
    return _evidence_tree(top)


def test_sweep_packs_the_evidence_of_tasks_closed_30_days_ago(
    evidence: Harness,
) -> None:
    """AC-4 (#1440): evidence/100/ (closed 40 days ago) becomes 100.tar.zst holding the same
    entries, the directory gone; closed 10 days ago, changed 5 days ago, open, held by a
    commitment and with a worktree stay as they were. A run again packs nothing twice."""
    root = evidence.data / "evidence"
    trees = {n: _evidence_tree(root / str(n)) for n in (100, 101, 102, 300, 700, 800)}
    _, line = _sweep(evidence, "--no-prune")
    steps = line["steps"]
    archive = root / "100.tar.zst"
    assert f"evidence_packed:100:{archive.stat().st_size}" in steps
    assert not (root / "100").exists()
    assert _unpacked(evidence, archive) == trees[100]
    assert "evidence_kept:300:open" in steps
    assert "evidence_kept:700:commitment" in steps
    assert "evidence_kept:800:worktree" in steps
    assert "evidence_recent:2" in steps
    for n in (101, 102, 300, 700, 800):
        assert _evidence_tree(root / str(n)) == trees[n], n
        assert not (root / f"{n}.tar.zst").exists()
    assert sorted(p.name for p in root.iterdir()) == sorted(
        ["0100", "100.tar.zst", "101", "102", "300", "700", "800", "notes"]
    )
    assert not [s for s in steps if ":0100" in s]
    # 102 changed within 30 days: its Issue is not read.
    assert not [c for c in evidence.calls("gh") if c.endswith(("/issues/102", "/0100"))]
    packed = archive.read_bytes()
    zstd_calls = evidence.calls("zstd")
    _, line = _sweep(evidence, "--no-prune")
    assert not [s for s in line["steps"] if s.startswith("evidence_packed:")]
    assert archive.read_bytes() == packed
    assert evidence.calls("zstd") == zstd_calls


@pytest.mark.parametrize(
    "how, reason",
    [("zstd_fail", "pack_failed"), ("zstd_tamper", "unpack_mismatch")],
)
def test_sweep_keeps_the_evidence_when_packing_fails(
    evidence: Harness, how: str, reason: str
) -> None:
    """AC-4 (#1440): zstd failing, or an archive that unpacks to other bytes, keeps
    evidence/100/ as it was, leaves no archive or temporary file, and names 100."""
    root = evidence.data / "evidence"
    before = _evidence_tree(root / "100")
    evidence.write(how, "")
    _, line = _sweep(evidence, "--no-prune")
    assert f"evidence_failed:100:{reason}" in line["steps"]
    assert _evidence_tree(root / "100") == before
    assert sorted(p.name for p in root.iterdir()) == sorted(
        [".100.pack_failed", "0100", "100", "101", "102", "300", "700", "800", "notes"]
    )
    assert not list(evidence.temp.glob("evidence-*"))
    # #1440 review: the next sweep leaves it alone, without zstd, until something in
    # it is newer than the stamp.
    calls = evidence.calls("zstd")
    _, line = _sweep(evidence, "--no-prune")
    assert "evidence_kept:100:failed_before" in line["steps"]
    assert evidence.calls("zstd") == calls
    stamp = root / ".100.pack_failed"
    os.utime(stamp, (time.time() - 50 * DAY,) * 2)
    newer = root / "100" / "added.txt"
    newer.write_text("added", encoding="utf-8")
    _age(root / "100", 45)  # newer than the stamp, yet untouched for 30 days
    _, line = _sweep(evidence, "--no-prune")
    assert f"evidence_failed:100:{reason}" in line["steps"]
    assert len(evidence.calls("zstd")) > len(calls)


def test_sweep_never_packs_an_evidence_directory_with_a_keep_file(
    evidence: Harness,
) -> None:
    """#1440 review: <n>/.keep (a long-lived input, such as evidence/1100/ for filings
    fetch) keeps <n>/ for good, without reading the Issue."""
    root = evidence.data / "evidence"
    (root / "100" / ".keep").write_text("", encoding="utf-8")
    _age(root / "100", 40)
    _, line = _sweep(evidence, "--no-prune")
    assert "evidence_kept:100:keep" in line["steps"]
    assert (root / "100" / "summary.md").is_file()
    assert not (root / "100.tar.zst").exists()
    assert not [c for c in evidence.calls("gh") if c.endswith("/issues/100")]


def test_sweep_cleans_what_a_killed_pack_left_a_day_ago(evidence: Harness) -> None:
    """#1440 review: a pack killed with SIGKILL leaves evidence/.<n>.*.tar.zst.partial and
    $TMPDIR/evidence-<n>-*; a day later the next sweep removes them, newer ones stay."""
    root = evidence.data / "evidence"
    old_partial = root / ".900.abc.tar.zst.partial"
    new_partial = root / ".901.def.tar.zst.partial"
    old_tmp = evidence.temp / "evidence-900-xyz"
    new_tmp = evidence.temp / "evidence-901-xyz"
    for f in (old_partial, new_partial):
        f.write_bytes(b"part")
    for d in (old_tmp, new_tmp):
        (d / "900" / "ro").mkdir(parents=True)
        (d / "900" / "ro" / "a.txt").write_text("a", encoding="utf-8")
        (d / "900" / "ro").chmod(0o500)
    _age(old_tmp, 2)
    os.utime(old_partial, (time.time() - 2 * DAY,) * 2)
    _, line = _sweep(evidence, "--no-prune")
    steps = line["steps"]
    assert f"evidence_cleaned:{old_partial.as_posix()}" in steps
    assert f"evidence_cleaned:{old_tmp.as_posix()}" in steps
    assert not old_partial.exists() and not old_tmp.exists()
    assert new_partial.exists() and new_tmp.exists()
    (new_tmp / "900" / "ro").chmod(0o700)


def test_a_pack_ended_by_sigterm_leaves_nothing_behind(evidence: Harness) -> None:
    """#1440 review: SIGTERM while zstd writes: zstd is killed, the temporary archive and
    unpack directory go, <n>/ stays, a failure is printed and stamped."""
    root = evidence.data / "evidence"
    before = _evidence_tree(root / "100")
    evidence.write("zstd_sleep", "")
    env = {
        **os.environ,
        "PATH": f"{evidence.bin}{os.pathsep}{os.environ.get('PATH', '')}",
        "FAKE_DIR": evidence.fake.as_posix(),
        "TMPDIR": evidence.temp.as_posix(),
        "STOCK_PYTHON": sys.executable,
    }
    closed = datetime.fromtimestamp(time.time() - 40 * DAY, tz=timezone.utc).isoformat()
    process = subprocess.Popen(
        [
            sys.executable,
            str(evidence.ops / "evidence_pack.py"),
            "pack",
            str(root),
            "100",
        ]
        + ["--closed-at", closed],
        env=env,
        stdout=subprocess.PIPE,
        text=True,
    )
    pid_file = evidence.fake / "zstd.pid"
    deadline = time.monotonic() + 30
    while not pid_file.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert pid_file.exists(), "zstd never started"
    zstd_pid = int(pid_file.read_text().strip())
    process.terminate()
    out, _ = process.communicate(timeout=30)
    assert out.strip() == "evidence_failed:100:interrupted:SIGTERM"
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            os.kill(zstd_pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    else:
        raise AssertionError("zstd still runs")
    assert _evidence_tree(root / "100") == before
    assert not list(root.glob(".100.*partial"))
    assert (root / ".100.pack_failed").is_file()
    assert not list(evidence.temp.glob("evidence-*"))


def test_sweep_keeps_the_evidence_next_to_an_archive(evidence: Harness) -> None:
    """#1440: an evidence/100.tar.zst already there (a delete that failed before) keeps
    evidence/100/ and the archive as they are."""
    root = evidence.data / "evidence"
    (root / "100.tar.zst").write_bytes(b"older")
    _, line = _sweep(evidence, "--no-prune")
    assert "evidence_kept:100:archive_exists" in line["steps"]
    assert (root / "100" / "summary.md").is_file()
    assert (root / "100.tar.zst").read_bytes() == b"older"


@pytest.mark.parametrize("branch", ["local/x", "task/700-y", None])
def test_sweep_keeps_a_task_its_worktree_names_either_way(
    held: Harness, branch: str | None
) -> None:
    """#1799 決定 7979629589: worktree task-100-x on another branch keeps t100; on
    task/700-y it keeps both t100 and t700."""
    _promise_kept(held, "c1")
    _promise_kept(held, "c2")
    held.write(
        "git_worktrees.txt",
        f"worktree {held.repo.as_posix()}\nHEAD {SHA}\nbranch refs/heads/master\n\n"
        f"worktree {(held.root / 'task-100-x').as_posix()}\nHEAD {SHA}\n"
        + (f"branch refs/heads/{branch}\n\n" if branch else "detached\n\n"),
    )
    _, line = _sweep(held, "--no-prune")
    steps = line["steps"]
    kept = {n: (held.home / f"t{n}" / "b1").is_dir() for n in (100, 700)}
    assert kept == {100: True, 700: branch == "task/700-y"}, steps
    assert f"sweep_kept:dir:{(held.home / 't100').as_posix()}:worktree" in steps
    assert "sweep_kept:docker:100:worktree" in steps


@pytest.mark.skipif(shutil.which("zstd") is None, reason="no zstd on PATH")
def test_sweep_packs_with_the_real_zstd(evidence: Harness) -> None:
    """#1440: the real zstd; the archive unpacks with the command docs/ops/LOCAL.md gives."""
    (evidence.bin / "zstd").unlink()
    root = evidence.data / "evidence"
    before = _evidence_tree(root / "100")
    _, line = _sweep(evidence, "--no-prune")
    archive = root / "100.tar.zst"
    assert f"evidence_packed:100:{archive.stat().st_size}" in line["steps"]
    out = evidence.root / "real"
    out.mkdir()
    subprocess.run(
        f'zstd -dc "{archive}" | tar -xf - -C "{out}"', shell=True, check=True
    )
    assert _evidence_tree(out / "100") == before


@pytest.mark.parametrize("how", ["fails", "empty", "other-checkout", "not-worked-out"])
def test_sweep_deletes_nothing_of_a_task_without_a_worktree_list(
    held: Harness, how: str
) -> None:
    """PR #942 review M2: git worktree list failing, answering nothing, or not listing this
    checkout (it was not read) keeps every task's directory and Docker resources; so does
    cj task-worktrees failing on a list that was read (#1799)."""
    _promise_kept(held, "c1")
    _promise_kept(held, "c2")
    if how == "fails":
        held.write("git_worktree_fails", "")
    elif how == "empty":
        held.write("git_worktrees.txt", "")
    elif how == "not-worked-out":
        helper = held.ops / "coordinator_json.py"
        text = helper.read_text(encoding="utf-8")
        there = 'if command == "task-worktrees":\n'
        assert text.count(there) == 1
        helper.write_text(
            text.replace(there, there + "        return 1\n"), encoding="utf-8"
        )
    else:
        held.write(
            "git_worktrees.txt",
            f"worktree {(held.root / 'elsewhere').as_posix()}\nHEAD {SHA}\n\n",
        )
    _, line = _sweep(held)
    steps = line["steps"]
    assert "sweep_skipped:worktrees_unreadable" in steps
    for n in (100, 700):
        assert (
            f"sweep_kept:dir:{(held.home / f't{n}').as_posix()}:worktrees_unreadable"
            in steps
        )
        assert f"sweep_kept:docker:{n}:worktrees_unreadable" in steps
        assert (held.home / f"t{n}" / "b1").is_dir()
    assert _docker_left(held, "volumes") == ["task-100_research", "t700_stock-data"]
    assert steps[-1] == "docker_prune_skipped:worktrees_unreadable"
    assert not [c for c in held.calls("docker") if re.search(r"\brmi?\b|prune", c)]


def test_sweep_refuses_to_run_from_the_release_checkout(held: Harness) -> None:
    """PR #942 review S3: the release checkout sees no task worktree, so a sweep from it
    refuses (exit 2, error set) and deletes nothing, as deploy.sh does."""
    _promise_kept(held, "c1")
    _promise_kept(held, "c2")
    result = held.run(
        "sweep.sh",
        STOCK_RELEASE_DIR=held.repo.as_posix(),
        CLAUDE_CODE_SESSION_ID=S_SELF,
    )
    assert result.returncode == 2, result.stdout + result.stderr
    line = _json_line(result)
    assert line["steps"] == [] and "發佈 checkout" in line["error"]
    assert (held.home / "t100").is_dir()
    assert held.calls("docker") == []


def test_close_task_keeps_the_closed_tasks_dir_a_commitment_holds(
    close: Harness,
) -> None:
    """PR #942 review M1: the coordinator keeps ~/t<issue> by a commitment and no
    --extra-dir; the sweep in the same close_task.sh run (Issue closed, worktree gone)
    keeps it."""
    (close.home / "t282" / "b1").mkdir(parents=True)
    _issue(close, 282, "closed")
    _promise(close, "c1", 282, "結案先不清 ~/t282")
    # What git lists once the close removed the task's worktree.
    close.write(
        "git_worktrees.txt",
        f"worktree {close.repo.as_posix()}\nHEAD {SHA}\n\n"
        f"worktree {close.other.as_posix()}\nHEAD {SHA}\n"
        "branch refs/heads/task/253-other\n\n",
    )
    result = close.close_task(STOCK_SWEEP="on", CLAUDE_CODE_SESSION_ID=S_SELF)
    assert result.returncode == 0, result.stdout + result.stderr
    steps = _json_line(result)["steps"]
    assert (
        f"sweep:sweep_kept:dir:{(close.home / 't282').as_posix()}:commitment" in steps
    )
    assert (close.home / "t282" / "b1").is_dir()


def test_close_task_runs_the_sweep_after_its_own_cleanup(close: Harness) -> None:
    """#941: after a close, the sweep's steps follow the task's own as sweep:<step>; it runs
    with --no-prune (the close pruned), and a dry run does not sweep."""
    _task_file(close, 100)
    _issue(close, 100, "closed")
    result = close.close_task(
        close.extra, STOCK_SWEEP="on", CLAUDE_CODE_SESSION_ID=S_SELF
    )
    assert result.returncode == 0, result.stdout + result.stderr
    steps = _json_line(result)["steps"]
    first = next(i for i, s in enumerate(steps) if s.startswith("sweep:"))
    assert steps.index("docker_prune_skipped:no_task_resources") < first
    assert f"sweep:sweep_removed:dir:{(close.home / 't100').as_posix()}" in steps
    assert "sweep:docker_prune_skipped:not_requested" in steps
    assert not (close.home / "t100").exists()
    (close.home / "t100").mkdir()
    close.write("branches.txt", "master\ntask/282-dryrun\n")
    close.wt.mkdir(parents=True, exist_ok=True)
    result = close.run(
        "close_task.sh",
        "282",
        "--no-board",
        STOCK_SWEEP="on",
        CLAUDE_CODE_SESSION_ID=S_SELF,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "sweep_skipped:no_board" in _json_line(result)["steps"]
    assert (close.home / "t100").is_dir()


@pytest.mark.parametrize("how", ["exit", "no-json"])
def test_close_task_goes_on_when_the_sweep_fails(close: Harness, how: str) -> None:
    """#941: a sweep that fails or prints no JSON is one sweep_failed step; the close is
    done (exit 0, board 完成)."""
    body = "echo boom >&2; exit 3\n" if how == "exit" else "echo not json\n"
    (close.ops / "sweep.sh").write_text(body, encoding="utf-8", newline="\n")
    result = close.close_task(close.extra, STOCK_SWEEP="on")
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    assert ("sweep_failed:3" if how == "exit" else "sweep_failed:0") in line["steps"]
    assert line["board"] == "完成"


@pytest.mark.parametrize("catalog", [True, False])
def test_codex_dispatch(dispatch: Harness, catalog: bool) -> None:
    """#1738: the family's newest slug by the catalog's priority; no catalog, no --model."""
    worker = dispatch.repo / "backend" / "worker"
    worker.mkdir(parents=True)
    shutil.copyfile(
        ROOT / "backend/worker/agent_provider.py", worker / "agent_provider.py"
    )
    if catalog:
        codex = dispatch.home / ".codex"
        codex.mkdir(exist_ok=True)
        models = [
            {"slug": "gpt-7-sol", "priority": 1},
            {"slug": "gpt-6-astra", "priority": 4},
            {"slug": "gpt-7-astra", "priority": 2},
            {"slug": "gpt-8-astra", "priority": 3},
        ]
        (codex / "models_cache.json").write_text(
            json.dumps({"models": models}), encoding="utf-8"
        )
    result = dispatch.run(
        "dispatch.sh",
        "282",
        "dryrun",
        "--task-file",
        dispatch.task.as_posix(),
        "--provider",
        "codex",
        "--model",
        "sonnet",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    command = next(c for c in dispatch.calls("orca") if c.startswith("terminal create"))
    flags = "--model gpt-7-astra " if catalog else ""
    assert (
        f"STOCK_AGENT_PROVIDER=codex codex {flags}-c model_reasoning_effort=low"
        in command
    )
    assert "claude" not in command.lower()
    assert _json_line(result)["settings"] == ""


def test_codex_dispatch_blocks_mismatch(dispatch: Harness) -> None:
    worker = dispatch.repo / "backend" / "worker"
    worker.mkdir(parents=True)
    shutil.copyfile(
        ROOT / "backend/worker/agent_provider.py", worker / "agent_provider.py"
    )
    result = dispatch.run(
        "dispatch.sh",
        "282",
        "dryrun",
        "--task-file",
        dispatch.task.as_posix(),
        "--effort",
        "high",
        STOCK_AGENT_PROVIDER="codex",
    )
    assert result.returncode == 64
    assert "unsupported Codex" in result.stderr
