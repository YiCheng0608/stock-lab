"""tools/ops/close_task.sh: the task's Docker resources (#360, #1503) and scratchpads (#472).

Moved out of test_coordinator_scripts.py unchanged (#1758), so CI can run them in another
backend shard (tools/ci/suite_split.py). The harness, its fakes (docker is always one) and
the fixture close stay there.
"""

# The fixtures (close, docker, h, swept)
# come from test_coordinator_scripts; pytest hands them over by parameter name, which ruff
# reads as a redefinition.
# ruff: noqa: F811

from __future__ import annotations

import json
import os
import re
import shutil
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_coordinator_scripts import (  # noqa: F401  (the fixtures)
    BASH,
    INTEGRATION,
    KINDS,
    OURS,
    PROD,
    SHA,
    S_ENG,
    S_HANDOVER,
    S_OTHER,
    S_SELF,
    THEIRS,
    Harness,
    _assert_nothing_deleted,
    _docker_left,
    _docker_names,
    _docker_settings,
    _docker_steps,
    _git_subcommands,
    _integration_green,
    _issue,
    _json_line,
    _link,
    _set_docker,
    _sweep,
    _task_file,
    close,
    docker,
    h,
    swept,
)

pytestmark = pytest.mark.skipif(BASH is None, reason="bash is required")


DOCKER_DELETES = (
    "rm ",
    "rmi ",
    "volume rm ",
    "network rm ",
    "image prune",
    "builder prune",
)


def _docker_deletes(h: Harness) -> list[str]:
    return [c for c in h.calls("docker") if c.startswith(DOCKER_DELETES)]


def _removed(kinds: dict) -> list[str]:
    return [
        f"docker_removed:{KINDS[kind]}:{name}"
        for kind in KINDS
        for name in _docker_names(kinds[kind])
    ]


def _assert_theirs_left(h: Harness) -> None:
    for kind in KINDS:
        assert _docker_left(h, kind) == _docker_names(THEIRS[kind]), kind


def test_close_task_removes_the_docker_resources_named_for_the_task(
    docker: Harness,
) -> None:
    """AC-1 (#360): every kind of the task's resources goes, containers first, each by name
    (images as repository:tag, never -f); base images, dangling ones, other projects' and
    those of Issues 2820 and 28 stay. With no other Docker task, dangling images and build
    cache are pruned last."""
    result = docker.close_task(docker.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    assert _docker_steps(line) == _removed(OURS) + [
        "docker_pruned:images",
        "docker_pruned:build_cache",
    ]
    steps = line["steps"]
    assert steps.index(f"extra_removed:{docker.extra.as_posix()}") < steps.index(
        "docker_removed:container:t282-a-backend-1"
    )
    _assert_theirs_left(docker)
    assert _docker_deletes(docker) == [
        *(f"rm {name}" for name in _docker_names(OURS["containers"])),
        *(f"rmi {name}" for name in OURS["images"]),
        *(f"volume rm {name}" for name in OURS["volumes"]),
        *(f"network rm {name}" for name in OURS["networks"]),
        "image prune -f",
        "builder prune -f --all --filter until=168h",
    ]
    assert line["board"] == "完成"


def test_close_task_keeps_another_issues_directory_of_another_project(
    close: Harness,
) -> None:
    """PR #1949 review 4: --extra-dir ~/t2, or a directory in it, while closing 282: 2 is
    another project's, so it stays; ~/t3, whose task file is this project's, and t282 go.
    #1973: ~/t4, which nothing says is ours, stays as in the sweep; a t<n> elsewhere is not
    ~/t<n> and goes. What each held is a step (AC-4)."""
    listing = json.loads((close.fake / "orca_worktree_list.json").read_text("utf-8"))
    listing["result"]["worktrees"].append(
        {"repoId": "repo-other", "path": "/x/task-2-dev", "branch": ""}
    )
    close.answer("orca_worktree_list", listing)
    inside, whole, free = (close.home / x for x in ("t2/b1", "t2", "t3"))
    inside.mkdir(parents=True)
    _task_file(close, 3)
    unknown, elsewhere = close.home / "t4", close.root / "x" / "t4"
    for d in (unknown, elsewhere):
        d.mkdir(parents=True)
    result = close.close_task(inside, whole, free, unknown, elsewhere, close.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    steps = _json_line(result)["steps"]
    for kept in (inside, whole):
        assert f"extra_kept:{kept.as_posix()}:other_project:/x/task-2-dev" in steps
    assert inside.is_dir() and not free.exists() and not close.extra.exists()
    assert f"extra_kept:{unknown.as_posix()}:no_task_file" in steps
    assert unknown.is_dir() and not elsewhere.exists()
    head = f"extra_contents:{free.as_posix()}:"
    held = next(json.loads(s[len(head) :]) for s in steps if s.startswith(head))
    assert [x["name"] for x in held] == ["task/"] and held[0]["bytes"] > 0


def test_close_task_keeps_a_directory_named_through_dots(close: Harness) -> None:
    """PR #1975 review: ~/t5 stays, and so it does written ~/./t5 or ~/x/../t5."""
    home = close.home.as_posix()
    (close.home / "t5").mkdir()
    (close.home / "x").mkdir()
    dirs = {
        f"{home}/t5": "no_task_file",
        f"{home}/./t5": "path_not_plain",
        f"{home}/x/../t5": "path_not_plain",
    }
    args = [arg for d in dirs for arg in ("--extra-dir", d)]
    result = close.run("close_task.sh", "282", *args)
    assert result.returncode == 0, result.stdout + result.stderr
    steps = _json_line(result)["steps"]
    for d, why in dirs.items():
        assert f"extra_kept:{d}:{why}" in steps, steps
    assert (close.home / "t5").is_dir()


def test_close_task_deletes_its_own_directory_named_by_hand(close: Harness) -> None:
    """#1973: ~/t282 given as --extra-dir of 282 goes without a task file, as before, and so
    does a directory in it that is named like a task's."""
    named = close.home / "t282"
    (named / "t1").mkdir(parents=True)
    result = close.close_task(named / "t1", named)
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"extra_removed:{named.as_posix()}" in _json_line(result)["steps"]
    assert not named.exists()


@pytest.mark.parametrize(
    ("worktree", "file", "why"),
    [
        (True, None, None),
        (False, "ours", None),
        (False, None, "no_task_file"),
        (True, "other", "other_project:YiCheng0608/workflow"),
    ],
    ids=["worktree", "task-file", "neither", "other"],
)
def test_close_task_deletes_docker_resources_only_with_evidence(
    docker: Harness, worktree: bool, file: str | None, why: str | None
) -> None:
    """#1973 AC-3: the task's worktree or its task file says the Docker resources are this
    project's. A rerun after both are gone (--pr) cannot tell, and keeps them."""
    if file:
        _task_file(
            docker, 282, f"YiCheng0608/{'stock-lab' if file == 'ours' else 'workflow'}"
        )
    if not worktree:
        shutil.rmtree(docker.wt)
        docker.answer(
            "orca_worktree_list",
            {
                "ok": True,
                "result": {
                    "worktrees": [
                        {
                            "id": "x",
                            "path": docker.repo.as_posix(),
                            "branch": "refs/heads/master",
                        }
                    ]
                },
            },
        )
        docker.write(
            "git_worktrees.txt",
            f"worktree {docker.repo.as_posix()}\nHEAD {SHA}\n\n",
        )
    merged = json.loads((docker.fake / "gh_pr_list.json").read_text("utf-8"))[0]
    docker.answer("gh_pr_view", merged)
    result = docker.run("close_task.sh", "282", "--pr", "290")
    assert result.returncode == 0, result.stdout + result.stderr
    steps = _json_line(result)["steps"]
    if why:
        assert f"docker_kept:{why}" in steps
        assert _docker_deletes(docker) == []
    else:
        assert [s for s in steps if s.startswith("docker_removed:")] == _removed(OURS)


@pytest.mark.parametrize("how", ["other_worktree", "unreadable"])
def test_close_task_keeps_what_may_be_another_projects(
    docker: Harness, how: str
) -> None:
    """#1948: another repo has a worktree of its own 282 (or Orca does not say whose the
    repos are): the task's Docker resources and ~/t282 stay, with the reason, and the rest
    of the close goes on, the other --extra-dir too."""
    listing = json.loads((docker.fake / "orca_worktree_list.json").read_text("utf-8"))
    if how == "other_worktree":
        listing["result"]["worktrees"].append(
            {
                "repoId": "repo-other",
                "path": "/x/other-282",
                "branch": "refs/heads/task/282",
            }
        )
        why = "other_project:/x/other-282"
    else:
        listing["result"]["truncated"] = True
        why = "other_projects_unreadable"
    docker.answer("orca_worktree_list", listing)
    named = docker.home / "t282"
    (named / "b1").mkdir(parents=True)
    other = docker.root / "scratch"
    other.mkdir()
    result = docker.close_task(other, named)
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    assert f"docker_kept:{why}" in line["steps"]
    assert f"extra_kept:{named.as_posix()}:{why}" in line["steps"]
    assert (named / "b1").is_dir() and not other.exists()
    assert not docker.wt.exists()
    assert _docker_deletes(docker) == []
    for kind in KINDS:
        assert _docker_left(docker, kind) == _docker_names(OURS[kind] + THEIRS[kind])


@pytest.mark.parametrize(
    "row",
    [
        ("t282-a-web-1", "running", "nginx:1.27-alpine", "", "bridge"),
        ("busy", "running", "stock-lab-web:t282-a", "", "bridge"),
        ("busy", "running", "alpine:3.20", "t282_stock-data", "bridge"),
        ("busy", "running", "alpine:3.20", "userdata", "bridge,t282-a_default"),
        ("t282-a-scheduler-1", "paused", "alpine:3.20", "", "bridge"),
    ],
    ids=["named", "image", "volume", "network", "paused"],
)
def test_close_task_keeps_the_docker_resources_while_one_runs(
    docker: Harness, row: tuple
) -> None:
    """AC-1 (#360): a running container named for the task or using one of its images,
    volumes or networks: none of the task's resources is deleted, the JSON says which
    container and what was kept, and nothing is pruned. The close itself goes on."""
    _set_docker(docker, containers=OURS["containers"] + THEIRS["containers"] + [row])
    result = docker.close_task(docker.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    kept = [
        f"docker_kept:{KINDS[kind]}:{name}"
        for kind in KINDS
        for name in _docker_names(OURS[kind])
    ]
    assert _docker_steps(line) == [
        f"docker_running:{row[0]}",
        *kept,
        "docker_prune_skipped:running_containers",
    ]
    assert not _docker_deletes(docker)
    assert _docker_left(docker, "images") == OURS["images"] + THEIRS["images"]
    assert line["board"] == "完成" and not docker.wt.exists()


@pytest.mark.parametrize(
    "why",
    [
        "volume",
        "other-branch",
        "two-issues",
        "no-slug",
        "image-tag",
        "subtask",
        "unknown",
        "running",
    ],
)
def test_close_task_leaves_the_prune_to_the_last_docker_task(
    docker: Harness, why: str
) -> None:
    """AC-1 (#360): the task's own resources go, but dangling images and build cache stay
    while another Docker task is in progress: worktree task/253-other has resources named
    t253 (a volume, an image tag), or its HEAD holds INTEGRATION's first commit of its own
    (a Docker subtask), or git cannot tell (exit 128); or while any container runs."""
    first = "e" * 40
    reason = "docker_prune_skipped:other_docker_tasks:253"
    if why in ("volume", "other-branch", "two-issues", "no-slug"):
        _set_docker(
            docker, volumes=OURS["volumes"] + THEIRS["volumes"] + ["t253_stock-data"]
        )
        if why == "other-branch":  # #1799: the folder names the task
            listing = (docker.fake / "git_worktrees.txt").read_text(encoding="utf-8")
            there = "branch refs/heads/task/253-other"
            assert there in listing
            docker.write(
                "git_worktrees.txt",
                listing.replace(there, "branch refs/heads/local/253-tmp"),
            )
        elif why == "two-issues":  # the folder names 900, the branch 253: both count
            listing = (docker.fake / "git_worktrees.txt").read_text(encoding="utf-8")
            assert "/task-253-other" in listing
            docker.write(
                "git_worktrees.txt",
                listing.replace("/task-253-other", "/task-900-other"),
            )
        elif why == "no-slug":  # PR #1805 review 7980234045: only the branch task/253
            listing = (docker.fake / "git_worktrees.txt").read_text(encoding="utf-8")
            assert "/task-253-other" in listing and "task/253-other\n" in listing
            docker.write(
                "git_worktrees.txt",
                listing.replace("/task-253-other", "/other").replace(
                    "task/253-other\n", "task/253\n"
                ),
            )
    elif why == "image-tag":
        _set_docker(
            docker, images=OURS["images"] + THEIRS["images"] + ["stock-lab-api:t253"]
        )
    elif why in ("subtask", "unknown"):
        docker.write("git_rev_list.txt", f"{first}\n{'f' * 40}\n")
        docker.write(f"git_ancestor_exit_{first}", "0" if why == "subtask" else "128")
    else:
        row = ("user-web", "running", "nginx:1.27-alpine", "", "bridge")
        _set_docker(
            docker, containers=OURS["containers"] + THEIRS["containers"] + [row]
        )
        reason = "docker_prune_skipped:running_containers"
    result = docker.close_task(docker.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    assert _docker_steps(line) == _removed(OURS) + [reason]
    assert not [c for c in docker.calls("docker") if "prune" in c]
    if why == "subtask":
        assert f"merge-base --is-ancestor {first} {SHA}" in _git_subcommands(docker)


def test_close_task_prunes_when_no_other_worktree_is_a_docker_subtask(
    docker: Harness,
) -> None:
    """AC-1 (#360): INTEGRATION has commits of its own, but task/253-other's HEAD holds none
    of them (merge-base exit 1): it is no Docker task, so the prune runs."""
    first = "e" * 40
    docker.write("git_rev_list.txt", f"{first}\n")
    docker.write(f"git_ancestor_exit_{first}", "1")
    result = docker.close_task(docker.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _docker_steps(_json_line(result))[-2:] == [
        "docker_pruned:images",
        "docker_pruned:build_cache",
    ]
    assert any(
        c.startswith(
            f"rev-list --first-parent --reverse origin/master..origin/{INTEGRATION}"
        )
        for c in _git_subcommands(docker)
    )


@pytest.mark.parametrize("case", ["master", "integration", "no-board"])
def test_close_task_prunes_only_for_a_docker_task(close: Harness, case: str) -> None:
    """#360: a task with no Docker resources deletes nothing in Docker; it prunes only when
    it is a Docker subtask (its PR went into an integration branch). A dry run (--no-board)
    never prunes, even with resources of its own."""
    args = ["--extra-dir", close.extra.as_posix()]
    if case == "integration":
        _integration_green(close)
    elif case == "no-board":
        _set_docker(close, volumes=["t282_stock-data"])
        args.insert(0, "--no-board")
    result = close.run("close_task.sh", "282", *args)
    assert result.returncode == 0, result.stdout + result.stderr
    expected = {
        "master": ["docker_none", "docker_prune_skipped:no_task_resources"],
        "integration": [
            "docker_none",
            "docker_pruned:images",
            "docker_pruned:build_cache",
        ],
        "no-board": [
            "docker_removed:volume:t282_stock-data",
            "docker_prune_skipped:not_requested",
        ],
    }[case]
    assert _docker_steps(_json_line(result)) == expected
    assert bool([c for c in close.calls("docker") if "prune" in c]) == (
        case == "integration"
    )


@pytest.mark.parametrize("how", ["missing", "down", "hangs"])
def test_close_task_skips_docker_when_it_does_not_answer(
    docker: Harness, how: str
) -> None:
    """AC-1 (#360): no docker command, no daemon, or a daemon that does not answer within the
    time limit: one docker_skipped step, nothing in Docker deleted, and the close is done."""
    docker.write(f"docker_{how}", "")
    started = datetime.now()
    result = docker.close_task(docker.extra, CLOSE_TASK_DOCKER_TIMEOUT="2")
    elapsed = (datetime.now() - started).total_seconds()
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    reason = {"missing": "no_docker", "down": "daemon_unreachable", "hangs": "timeout"}[
        how
    ]
    assert _docker_steps(line) == [f"docker_skipped:{reason}"]
    assert len(docker.calls("docker")) == 1 and not _docker_deletes(docker)
    assert _docker_left(docker, "volumes") == OURS["volumes"] + THEIRS["volumes"]
    assert line["board"] == "完成" and "task/282-dryrun" not in docker.branches()
    # The fake would hang for 60 s: only the time limit ends it.
    assert elapsed < 40


def test_close_task_reports_a_docker_resource_it_could_not_delete(
    docker: Harness,
) -> None:
    """#360: a volume docker refuses to delete is a docker_failed step; the other resources
    and the prune still go, and the close does not fail."""
    docker.write("docker_fails.txt", "t282_stock-data\n")
    result = docker.close_task(docker.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    steps = _docker_steps(_json_line(result))
    expected = _removed(OURS)
    expected[expected.index("docker_removed:volume:t282_stock-data")] = (
        "docker_failed:volume:t282_stock-data"
    )
    assert steps == expected + ["docker_pruned:images", "docker_pruned:build_cache"]
    assert "t282_stock-data" in _docker_left(docker, "volumes")


def test_close_task_prunes_while_only_the_production_containers_run(
    docker: Harness,
) -> None:
    """AC-1 (#941): the production project's running api and web do not hold up the prune:
    the task's resources go, then dangling images and build cache, and production's
    images, volume and network stay. Before #941 any running container skipped it."""
    _set_docker(docker, containers=OURS["containers"] + THEIRS["containers"] + PROD)
    _set_docker(
        docker,
        volumes=OURS["volumes"]
        + THEIRS["volumes"]
        + ["stock-lab_stock-data", "stock-lab-research"],
    )
    result = docker.close_task(docker.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    assert _docker_steps(line) == _removed(OURS) + [
        "docker_pruned:images",
        "docker_pruned:build_cache",
    ]
    assert _docker_left(docker, "containers") == _docker_names(
        THEIRS["containers"] + PROD
    )
    assert _docker_left(docker, "volumes")[-2:] == [
        "stock-lab_stock-data",
        "stock-lab-research",
    ]
    assert "stock-lab-backend:latest" in _docker_left(docker, "images")


@pytest.mark.parametrize("why", ["other-task", "no-project", "other-project"])
def test_close_task_with_production_running_still_skips_the_prune_for_other_work(
    docker: Harness, why: str
) -> None:
    """AC-1 (#941): with production running, the prune is still left alone while another
    Docker task is in progress (worktree task/253-other has a t253 volume), or while a
    container of no compose project (a research `docker run`) or of another project runs."""
    containers = OURS["containers"] + THEIRS["containers"] + PROD
    reason = "docker_prune_skipped:running_containers"
    if why == "other-task":
        _set_docker(
            docker, volumes=OURS["volumes"] + THEIRS["volumes"] + ["t253_stock-data"]
        )
        reason = "docker_prune_skipped:other_docker_tasks:253"
    elif why == "no-project":
        containers.append(
            ("research", "running", "stock-lab-backend:v1", "stock-lab-research", "")
        )
    else:
        containers.append(
            ("myproj-app-1", "running", "myproj-app:latest", "", "bridge", "myproj")
        )
    _set_docker(docker, containers=containers)
    result = docker.close_task(docker.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _docker_steps(_json_line(result)) == _removed(OURS) + [reason]
    assert not [c for c in docker.calls("docker") if "prune" in c]


def test_docker_listing_asks_for_the_compose_project_label(docker: Harness) -> None:
    """#941: the container listing carries the compose project, which tells production's
    containers apart."""
    docker.close_task(docker.extra)
    ps = next(c for c in docker.calls("docker") if c.startswith("ps -a"))
    assert ps.endswith('\t{{.Label "com.docker.compose.project"}}')


# --- #1503: the task name rule written once, the Docker settings failing safe -------------

# Names around Issue 36 (and 3, 360, 776): the rule before #1503, written out, judges each the
# same as task_name_re built from workflow.json task_prefixes.
RULE_NAMES = (
    "t36",
    "t360",
    "t036",
    "t3",
    "t36x",
    "t36.1",
    "t36-a",
    "t36_b",
    "t36-",
    "t36.",
    "task-36",
    "task-36_x",
    "task-36-x",
    "task-36.y",
    "task-36x",
    "task-360",
    "task-036",
    "task36",
    "task--36",
    "t-36",
    "tt36",
    "xt36",
    "T36",
    "TASK-36",
    "ta36",
    "t",
    "task-",
    "36",
    "",
    "stock-lab",
    "stock-lab-backend",
    "stock-lab_stock-data",
    "stock-lab-research",
    "task-776_research",
    "t776",
    "evidence/36",
    "t36/x",
    "t 36",
    "-t36",
    "t36　",
)
RULE_ISSUES = ("36", "3", "360", "776", "036")


def test_the_task_name_rule_judges_as_before(h: Harness) -> None:
    """AC-2 (#1503): owned_name (docker_cleanup, docker_task_issues) and sweep.sh's listing
    (awk, task_name_re) give every name the same answer as the rule written out before,
    ^(t|task-)<n>([-_.]|$); sweep.sh's commitments (Python, task_prefix_alt) the same as
    its old pattern."""
    names = "\n".join(RULE_NAMES) + "\n"
    h.write("names.txt", names)
    code = r"""
script_dir="$1"; . "$script_dir/coordinator_lib.sh" || exit 9
printf 'alt\t%s\n' "$task_prefix_alt"
while IFS= read -r name; do
  for n in 36 3 360 776 036; do
    old=0 new=0
    [[ "$name" =~ ^(t|task-)$n([-_.]|$) ]] && old=1
    owned_name "$n" "$name" && new=1
    printf 'owned\t%s\t%s\t%s\t%s\n' "$n" "$name" "$old" "$new"
  done
done < "$FAKE_DIR/names.txt"
# The listing's numbers: the old awk and the new one, over the same names.
listing="$(sed 's/^/volume\t/' "$FAKE_DIR/names.txt")"
old="$(printf '%s\n' "$listing" | awk -F '\t' '{ if (match($2, /^(t|task-)[0-9]+([-_.]|$)/)) { s = substr($2, 1, RLENGTH); gsub(/[^0-9]/, "", s); print $2 "=" (s + 0) } }')"
new="$(printf '%s\n' "$listing" | awk -F '\t' -v re="$task_name_re" '{ if (match($2, re)) { s = substr($2, 1, RLENGTH); gsub(/[^0-9]/, "", s); print $2 "=" (s + 0) } }')"
printf 'awk_old\t%s\n' "$old" | paste -sd ' ' -
printf 'awk_new\t%s\n' "$new" | paste -sd ' ' -
"""
    result = h.run_bash(code, h.ops.as_posix())
    assert result.returncode == 0, result.stdout + result.stderr
    lines = [line.split("\t") for line in result.stdout.splitlines()]
    alt = next(line[1] for line in lines if line[0] == "alt")
    assert alt == "t|task-"
    owned = [line for line in lines if line[0] == "owned"]
    assert len(owned) == len(RULE_NAMES) * len(RULE_ISSUES)
    differ = [(n, name) for _, n, name, old, new in owned if old != new]
    assert differ == []
    # The table is not empty both ways: some names are owned, most are not.
    assert ("36", "task-36_x") in [
        (n, name) for _, n, name, _, new in owned if new == "1"
    ]
    assert ("36", "t360") in [(n, name) for _, n, name, _, new in owned if new == "0"]
    awk_old = next(line[1] for line in lines if line[0] == "awk_old")
    awk_new = next(line[1] for line in lines if line[0] == "awk_new")
    assert awk_new == awk_old and "task-776_research=776" in awk_new
    # sweep.sh's commitments: its pattern line, run with the prefixes as sweep.sh passes them.
    line = next(
        x.strip()
        for x in (h.ops / "sweep.sh").read_text(encoding="utf-8").splitlines()
        if x.strip().startswith("name = re.compile(")
    )
    scope = {"re": re, "sys": SimpleNamespace(argv=["-c", "ops", "logs", alt])}
    exec(line, scope)
    old = re.compile(r"(?<![A-Za-z0-9])(?:t|task-|evidence/)0*([0-9]+)(?![0-9])")
    texts = (
        *RULE_NAMES,
        "結案先不清 ~/t282",
        "留著 task-776_research 給 #790",
        "evidence/036 與 t0 與 task-007",
        "https://github.com/o/r/issues/36#issuecomment-1",
        "at36 xtask-36 t36x2 t 36",
    )
    for text in texts:
        assert scope["name"].findall(text) == old.findall(text), text


# (change to workflow.json, words of the step's reason): a key left out or empty, a value
# of the wrong form (a pattern that would take every name, a digit, not a list), and a
# production project named like a task's resources.
BAD_DOCKER_SETTINGS = [
    pytest.param({"compose_project": None}, "缺鍵 compose_project", id="no-project"),
    pytest.param({"task_prefixes": None}, "缺鍵 task_prefixes", id="no-prefixes"),
    pytest.param({"compose_project": ""}, "compose_project 要是", id="empty-project"),
    pytest.param({"task_prefixes": []}, "task_prefixes 要是", id="empty-prefixes"),
    pytest.param({"task_prefixes": [""]}, "task_prefixes 要是", id="empty-prefix"),
    pytest.param({"task_prefixes": [".*"]}, "task_prefixes 要是", id="pattern"),
    pytest.param({"task_prefixes": ["t|x"]}, "task_prefixes 要是", id="alternation"),
    pytest.param({"task_prefixes": ["t1"]}, "task_prefixes 要是", id="digit"),
    pytest.param({"task_prefixes": "t"}, "task_prefixes 要是", id="not-a-list"),
    pytest.param(
        {"compose_project": "Stock Lab"}, "compose_project 要是", id="bad-project"
    ),
    pytest.param(
        {"compose_project": "t36"}, "是任務資源的名字", id="project-is-a-task-name"
    ),
]


def _no_docker_delete(h: Harness) -> None:
    assert _docker_deletes(h) == []
    assert not [c for c in h.calls("docker") if "prune" in c]


@pytest.mark.parametrize(("change", "reason"), BAD_DOCKER_SETTINGS)
def test_close_task_deletes_no_docker_resource_with_bad_docker_settings(
    docker: Harness, change: dict, reason: str
) -> None:
    """AC-3 (#1503): a Docker key of workflow.json missing, empty or bad: close_task.sh
    calls no docker at all and says why in one step; the rest of the close runs as before
    (the --extra-dir goes, the board is set)."""
    _docker_settings(docker, change)
    result = docker.close_task(docker.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    steps = _docker_steps(line)
    assert len(steps) == 1 and steps[0].startswith("docker_skipped:config:"), steps
    assert reason in steps[0]
    assert docker.calls("docker") == []
    for kind in KINDS:
        assert _docker_left(docker, kind) == _docker_names(OURS[kind] + THEIRS[kind])
    assert f"extra_removed:{docker.extra.as_posix()}" in line["steps"]


@pytest.mark.parametrize(("change", "reason"), BAD_DOCKER_SETTINGS)
def test_sweep_deletes_no_docker_resource_with_bad_docker_settings(
    swept: Harness, change: dict, reason: str
) -> None:
    """AC-3 (#1503): the same for sweep.sh: no docker call, no prune, one step with the
    reason. A bad production project leaves the directories to the rules before; without
    good prefixes a commitment's t<n> cannot be read, so every task's directory stays
    (fewer deletes, never more)."""
    volumes = _docker_left(swept, "volumes")
    _docker_settings(swept, change)
    _, line = _sweep(swept)
    steps = line["steps"]
    config = [s for s in steps if s.startswith(("docker_", "sweep_kept:docker"))]
    assert len(config) == 1 and config[0].startswith("docker_skipped:config:"), steps
    assert reason in config[0]
    assert swept.calls("docker") == []
    for kind in KINDS:
        assert _docker_left(swept, kind), kind
    assert _docker_left(swept, "volumes") == volumes
    t100 = (swept.home / "t100").as_posix()
    if "task_prefixes" in change:
        assert "sweep_skipped:commitments_unreadable:task_prefixes" in steps
        assert f"sweep_kept:dir:{t100}:commitments_unreadable" in steps
        assert (swept.home / "t100" / "b1").is_dir()
    else:
        assert f"sweep_removed:dir:{t100}" in steps


@pytest.mark.parametrize("script", ["close_task.sh", "sweep.sh"])
def test_unreadable_settings_stop_before_any_delete(
    docker: Harness, script: str
) -> None:
    """AC-3 (#1503): workflow.json that cannot be read stops close_task.sh and sweep.sh
    at the start (#1433: exit 2, the path and the reason on stderr), before any docker
    call or directory delete."""
    (docker.ops / "workflow.json").write_text('{"github_owner": "x",', encoding="utf-8")
    (docker.home / "t100").mkdir()
    _issue(docker, 100, "closed")
    if script == "close_task.sh":
        result = docker.close_task(docker.extra)
    else:
        result = docker.run(script, STOCK_SWEEP="on", CLAUDE_CODE_SESSION_ID=S_SELF)
    assert result.returncode == 2, result.stdout + result.stderr
    assert "workflow.json" in result.stderr and "不是有效的 JSON" in result.stderr
    assert docker.calls("docker") == []
    _no_docker_delete(docker)
    assert (docker.extra / "deps" / "a.txt").is_file()
    assert (docker.home / "t100").is_dir()
    for kind in KINDS:
        assert _docker_left(docker, kind) == _docker_names(OURS[kind] + THEIRS[kind])


def test_docker_prune_refuses_bad_docker_settings(h: Harness) -> None:
    """#1503: docker_prune checks the settings itself (sweep.sh calls it at its end)."""
    _docker_settings(h, {"compose_project": None})
    code = r"""
script_dir="$1"; . "$script_dir/coordinator_lib.sh" || exit 9
steps=()
docker_prune "" ""
printf '%s\n' "${steps[@]}"
"""
    result = h.run_bash(code, h.ops.as_posix())
    assert result.returncode == 0, result.stdout + result.stderr
    (step,) = result.stdout.splitlines()
    assert (
        step.startswith("docker_prune_skipped:config:")
        and "缺鍵 compose_project" in step
    )
    assert h.calls("docker") == []


S_QUESTION = "55555555-5555-4555-8555-555555555555"  # named in a 提問, not a 開工
S_LINK = "66666666-6666-4666-8666-666666666666"  # its directory is a junction/symlink
S_MISSING = "77777777-7777-4777-8777-777777777777"  # named, but no directory
S_OLD = "88888888-8888-4888-8888-888888888888"  # in the task's old-format directory


def _start(
    *sessions: str,
    first: str = "回報：開工",
    cid: int = 1,
    tail: str = "",
    author: str = "OWNER",
) -> dict:
    lines = [first, "", "- branch：`task/282-dryrun`"]
    lines += [f"- session：`{s}`{tail}" for s in sessions]
    body = "\n".join(lines + ["- HEAD：`" + SHA + "`"])
    return {
        "id": cid,
        "author_association": author,
        "body": body,
        "html_url": f"https://github.com/YiCheng0608/stock-lab/issues/282#issuecomment-{cid}",
    }


def _old_format(path: Path) -> str:
    """The old Claude Code project directory name of a working directory."""
    return re.sub(r"[^A-Za-z0-9]", "-", path.as_posix())


def _session(top: Path, name: str, *files: str) -> Path:
    directory = top / name
    (directory / "scratchpad").mkdir(parents=True)
    for file in files or ("note.txt",):
        (directory / "scratchpad" / file).write_text(name, encoding="utf-8")
    return directory


def _scratch_steps(line: dict) -> list[str]:
    return [s for s in line["steps"] if s.startswith("scratchpad_")]


@pytest.fixture
def scratch(close: Harness):
    claude = close.temp / "claude"
    hashed, other = claude / "09e6f7bbfb126098", claude / "18fda106b57dcbd6"
    close.claude, close.hashed, close.other_project = claude, hashed, other
    eng = _session(hashed, S_ENG)
    # A junction (a symlink on Linux) inside the scratchpad, to a directory outside Temp.
    outside = close.root / "outside-node-modules"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep", encoding="utf-8")
    _link(outside, eng / "scratchpad" / "node_modules")
    close.outside = outside
    for name in (S_SELF, S_OTHER, S_QUESTION, "not-a-uuid"):
        _session(hashed, name)
    # Third level and first level, with an engineer's id as the name: not session
    # directories, so neither is deleted.
    _session(hashed / "deep", S_ENG)
    _session(claude, S_ENG)
    _session(other, S_HANDOVER)
    # The session directory itself is a junction/symlink to outside Temp: only the link goes.
    linked = close.root / "outside-session"
    _session(linked.parent, linked.name)
    _link(linked, other / S_LINK)
    close.linked = linked
    # The task's own old-format directory, and two that only look like it.
    old = claude / _old_format(close.wt)
    _session(old, S_OLD)
    close.old = old
    close.lookalikes = [
        claude / (_old_format(close.wt) + "-x"),
        claude / _old_format(close.root / "wt" / "task-2820-other"),
    ]
    for top in close.lookalikes:
        _session(top, S_OLD)
    close.answer(
        "gh_comments",
        [
            # As engineers write it: the model after the id.
            _start(S_ENG, cid=1, tail="（claude-opus-5-5）"),
            _start(S_QUESTION, first="提問：要不要換手？", cid=2),
            _start(S_HANDOVER, first="\n回報：開工（換手）", cid=3, author="MEMBER"),
            # The repo is public: an outside account names another task's live session.
            _start(S_OTHER, cid=5, author="NONE"),
            _start(S_OTHER, cid=6, author="CONTRIBUTOR"),
            # Not ids: a non-UUID, and S_OTHER with one more character.
            _start(
                S_LINK, S_SELF, S_MISSING, "not-a-uuid", S_OTHER + "0", S_ENG, cid=4
            ),
        ],
    )
    yield close
    for link in (eng / "scratchpad" / "node_modules", other / S_LINK):
        if link.is_symlink():
            link.unlink()
        elif link.is_junction():
            os.rmdir(link)


def test_close_task_removes_the_scratchpads_its_start_reports_name(
    scratch: Harness,
) -> None:
    """AC-1 (#472): the session directories every 回報：開工 names (a handover's too) and
    the task's old-format directory go; another session's (also when an outside account's
    回報：開工 names it, PR #485 review), this session's, a non-UUID name, a third-level and
    a first-level directory stay."""
    result = scratch.close_task(scratch.extra, CLAUDE_CODE_SESSION_ID=S_SELF)
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    hashed, other, old = scratch.hashed, scratch.other_project, scratch.old
    assert _scratch_steps(line) == [
        f"scratchpad_removed:{(hashed / S_ENG).as_posix()}",
        f"scratchpad_removed:{(other / S_HANDOVER).as_posix()}",
        f"scratchpad_removed:{(other / S_LINK).as_posix()}",
        f"scratchpad_skipped:own_session:{(hashed / S_SELF).as_posix()}",
        f"scratchpad_skipped:not_found:{S_MISSING}",
        f"scratchpad_removed:{(old / S_OLD).as_posix()}",
        f"scratchpad_removed:{old.as_posix()}",
    ]
    assert line["board"] == "完成"
    assert not (hashed / S_ENG).exists() and not (other / S_HANDOVER).exists()
    assert not old.exists()
    for kept in (
        hashed / S_SELF,
        hashed / S_OTHER,
        hashed / S_QUESTION,
        hashed / "not-a-uuid",
        hashed / "deep" / S_ENG,
        scratch.claude / S_ENG,
        *(top / S_OLD for top in scratch.lookalikes),
    ):
        assert (kept / "scratchpad" / "note.txt").is_file(), kept


@pytest.mark.skipif(
    os.name == "nt", reason="a fake Darwin uname turns Git Bash's paths off"
)
def test_close_task_finds_the_scratchpads_under_the_macos_root(
    scratch: Harness,
) -> None:
    """#937: on macOS Claude Code keeps scratchpads under /private/tmp/claude-<uid> and TEMP
    is not set; close_task.sh looks there (STOCK_CLAUDE_TMP_ROOT in its place here, with a
    uname that answers Darwin) and removes the same directories as under $TEMP/claude."""
    uname = scratch.bin / "uname"
    uname.write_text("#!/bin/sh\necho Darwin\n", encoding="utf-8")
    uname.chmod(0o755)
    result = scratch.run_bash(
        'unset TEMP; exec bash "$@"',
        (scratch.ops / "close_task.sh").as_posix(),
        "282",
        "--extra-dir",
        scratch.extra.as_posix(),
        CLAUDE_CODE_SESSION_ID=S_SELF,
        STOCK_CLAUDE_TMP_ROOT=scratch.claude.as_posix(),
    )
    assert result.returncode == 0, result.stdout + result.stderr
    steps = _scratch_steps(_json_line(result))
    assert f"scratchpad_removed:{(scratch.hashed / S_ENG).as_posix()}" in steps
    assert (
        f"scratchpad_skipped:own_session:{(scratch.hashed / S_SELF).as_posix()}"
        in steps
    )
    assert not (scratch.hashed / S_ENG).exists()
    assert (scratch.hashed / S_SELF / "scratchpad" / "note.txt").is_file()


def test_close_task_only_unlinks_links_in_and_at_a_scratchpad(scratch: Harness) -> None:
    """AC-3 (#472): a junction/symlink inside a session directory, and a session directory
    that is one, point outside Temp: each link is unlinked first, never followed, and what
    it points to stays as it was."""
    result = scratch.close_task(scratch.extra, CLAUDE_CODE_SESSION_ID=S_SELF)
    assert result.returncode == 0, result.stdout + result.stderr
    steps = _json_line(result)["steps"]
    inner = (scratch.hashed / S_ENG / "scratchpad" / "node_modules").as_posix()
    at = (scratch.other_project / S_LINK).as_posix()
    assert steps.index(f"unlinked:{inner}") < steps.index(
        f"scratchpad_removed:{(scratch.hashed / S_ENG).as_posix()}"
    )
    assert steps.index(f"unlinked:{at}") < steps.index(f"scratchpad_removed:{at}")
    assert (scratch.outside / "keep.txt").read_text(encoding="utf-8") == "keep"
    assert (scratch.linked / "scratchpad" / "note.txt").read_text(
        encoding="utf-8"
    ) == "outside-session"
    assert not os.path.lexists(at)


def test_close_task_does_not_follow_a_scratchpad_project_that_is_a_link(
    scratch: Harness,
) -> None:
    """AC-3 (#472): Temp/claude/<project> is a junction/symlink to outside Temp: the session
    directory under it is reached through a link, so it is refused, and the target stays."""
    target = scratch.root / "outside-project"
    _session(target, S_MISSING)
    project = scratch.claude / "2cefcad9e5e0d6ff"
    _link(target, project)
    scratch.answer("gh_comments", [_start(S_MISSING)])
    try:
        result = scratch.close_task(scratch.extra, CLAUDE_CODE_SESSION_ID=S_SELF)
    finally:
        if project.is_symlink():
            project.unlink()
        elif project.is_junction():
            os.rmdir(project)
    assert result.returncode == 0, result.stdout + result.stderr
    steps = _scratch_steps(_json_line(result))
    refused = f"scratchpad_skipped:refused:{(project / S_MISSING).as_posix()}:"
    assert len(steps) == 3 and steps[0].startswith(refused), steps
    assert (target / S_MISSING / "scratchpad" / "note.txt").is_file()


@pytest.mark.parametrize(
    "case",
    ["no_start", "outside_author", "unreadable", "not_found", "no_temp", "no_own_id"],
)
def test_close_task_skips_the_scratchpads_it_cannot_find(
    scratch: Harness, case: str
) -> None:
    """AC-2 (#472): no session id in the comments (or only in an outside account's), comments
    gh cannot read, a session with no directory, no TEMP, no CLAUDE_CODE_SESSION_ID (a shell
    outside Claude cannot tell its own directory, PR #485 review): a scratchpad_skipped step,
    nothing in Temp deleted, and the close done as before (exit 0, board 完成)."""
    env = {"CLAUDE_CODE_SESSION_ID": S_SELF}
    expected = {
        "no_start": ["scratchpad_skipped:no_session_id"],
        "outside_author": ["scratchpad_skipped:no_session_id"],
        "unreadable": ["scratchpad_skipped:comments_unreadable"],
        "not_found": [f"scratchpad_skipped:not_found:{S_MISSING}"],
        "no_temp": ["scratchpad_skipped:no_temp"],
        "no_own_id": ["scratchpad_skipped:no_own_session_id"],
    }[case]
    if case == "no_start":
        scratch.answer("gh_comments", [_start(S_ENG, first="回報：PR 已開")])
    elif case == "outside_author":
        scratch.answer(
            "gh_comments",
            [_start(S_ENG, author=a, cid=i) for i, a in enumerate(("NONE", "", None))],
        )
    elif case == "no_own_id":
        del env["CLAUDE_CODE_SESSION_ID"]
    elif case == "unreadable":
        scratch.write("gh_comments.fail", "HTTP 502")
        # Unreadable comments refuse the evidence check (#1545), even with evidence/<n>/
        # that checks out (#1557): a reason given lets the close reach the scratchpads.
    elif case == "not_found":
        scratch.answer("gh_comments", [_start(S_MISSING)])
    shutil.rmtree(scratch.old)
    if case == "no_temp":
        # Unset inside bash: Git Bash turns an empty or relative TEMP it is started with
        # into a path under the working directory.
        result = scratch.run_bash(
            'unset TEMP; exec bash "$@"',
            (scratch.ops / "close_task.sh").as_posix(),
            "282",
            "--extra-dir",
            scratch.extra.as_posix(),
            **env,
        )
    elif case == "unreadable":
        result = scratch.run(
            "close_task.sh",
            "282",
            "--extra-dir",
            scratch.extra.as_posix(),
            "--no-evidence-needed",
            "留言讀不到的測試",
            **env,
        )
    else:
        result = scratch.close_task(scratch.extra, **env)
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    assert _scratch_steps(line) == expected
    assert line["board"] == "完成" and "task/282-dryrun" not in scratch.branches()
    assert (scratch.hashed / S_ENG / "scratchpad" / "note.txt").is_file()


FAILING_RM = r"""#!/usr/bin/env bash
case "$*" in *"$FAIL_RM"*) echo "rm: cannot remove: Device or resource busy" >&2; exit 1 ;; esac
exec /bin/rm "$@"
"""


@pytest.mark.parametrize("case", ["rm_fails", "holds_git"])
def test_close_task_goes_on_when_a_scratchpad_cannot_be_deleted(
    scratch: Harness, case: str
) -> None:
    """AC-2 (#472): rm fails on the engineer's session directory, or guard_dir refuses it (a
    .git inside): a scratchpad_skipped step, the other scratchpads still go, and the close
    is done (exit 0, board 完成)."""
    eng = scratch.hashed / S_ENG
    env = {"CLAUDE_CODE_SESSION_ID": S_SELF}
    if case == "rm_fails":
        rm = scratch.bin / "rm"
        rm.write_text(FAILING_RM, encoding="utf-8", newline="\n")
        rm.chmod(0o755)
        env["FAIL_RM"] = S_ENG
        reason = f"scratchpad_skipped:delete_failed:{eng.as_posix()}"
    else:
        (eng / "scratchpad" / "repo" / ".git").mkdir(parents=True)
        reason = f"scratchpad_skipped:refused:{eng.as_posix()}:裡面有 .git"
    result = scratch.close_task(scratch.extra, **env)
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    steps = _scratch_steps(line)
    assert steps[0].startswith(reason), steps
    assert (
        f"scratchpad_removed:{(scratch.other_project / S_HANDOVER).as_posix()}" in steps
    )
    assert line["board"] == "完成"
    assert (eng / "scratchpad" / "note.txt").is_file()


def test_close_task_dry_run_leaves_the_scratchpads_alone(scratch: Harness) -> None:
    """#472: a dry run (--no-board) borrows a PR on a throwaway branch, and the Issue's
    engineer may still be at work: no scratchpad is read or deleted. The comments are
    read only by the evidence check (#1545: a dry run deletes --extra-dir too)."""
    result = scratch.run(
        "close_task.sh", "282", "--no-board", "--extra-dir", scratch.extra.as_posix()
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert _scratch_steps(_json_line(result)) == ["scratchpad_skipped:no_board"]
    assert "evidence_not_referenced" in _json_line(result)["steps"]
    assert [c.split("?")[0] for c in scratch.calls("gh") if "/comments" in c] == [
        "api repos/YiCheng0608/stock-lab/issues/282/comments",
        "api repos/YiCheng0608/stock-lab/issues/290/comments",
    ]
    assert (scratch.hashed / S_ENG / "scratchpad" / "note.txt").is_file()
    assert (scratch.old / S_OLD / "scratchpad" / "note.txt").is_file()


def test_close_task_removes_the_turn_hook_state_of_its_sessions(
    scratch: Harness,
) -> None:
    """#595: the turn hook's state files of the sessions the 回報：開工 comments name go
    with the scratchpads (one read of the comments); another session's stays, and a dry
    run touches none."""
    sessions = scratch.data / "logs" / "sessions"
    sessions.mkdir(parents=True)
    for sid in (S_ENG, S_HANDOVER, S_OTHER, S_SELF):
        (sessions / f"{sid}.json").write_text("{}", encoding="utf-8")
    # A write the hook did not finish: removed with its session's file.
    (sessions / f".{S_ENG}.json.tmp.4242").write_text("{", encoding="utf-8")
    (sessions / f".{S_OTHER}.json.tmp.4243").write_text("{", encoding="utf-8")
    dry = scratch.run(
        "close_task.sh", "282", "--no-board", "--extra-dir", scratch.extra.as_posix()
    )
    assert dry.returncode == 0, dry.stdout + dry.stderr
    assert "session_state_skipped:no_board" in _json_line(dry)["steps"]
    assert len(list(sessions.glob("*.json"))) == 4
    before = len(scratch.calls("gh"))
    result = scratch.close_task(scratch.extra, CLAUDE_CODE_SESSION_ID=S_SELF)
    assert result.returncode == 0, result.stdout + result.stderr
    steps = [s for s in _json_line(result)["steps"] if s.startswith("session_state_")]
    assert sorted(steps) == sorted(
        f"session_state_removed:{sid}" for sid in (S_ENG, S_HANDOVER, S_SELF)
    )
    assert sorted(p.name for p in sessions.iterdir()) == sorted(
        [f"{S_OTHER}.json", f".{S_OTHER}.json.tmp.4243"]
    )
    # One read of the Issue's comments in this run (the dry run, which read them for the
    # evidence check, #1545, deleted --extra-dir: this run has none to check).
    assert len([c for c in scratch.calls("gh")[before:] if "/comments" in c]) == 1


def test_close_task_reads_the_issue_comments_once_for_evidence_and_scratchpads(
    scratch: Harness,
) -> None:
    """#1545: the evidence check and the scratchpad cleanup share one read of the Issue's
    comments; the PR's comments are one more call."""
    result = scratch.close_task(scratch.extra, CLAUDE_CODE_SESSION_ID=S_SELF)
    assert result.returncode == 0, result.stdout + result.stderr
    steps = _json_line(result)["steps"]
    assert "evidence_not_referenced" in steps
    assert any(s.startswith("scratchpad_removed:") for s in steps), steps
    reads = [c.split("?")[0] for c in scratch.calls("gh") if "/comments" in c]
    assert reads == [
        "api repos/YiCheng0608/stock-lab/issues/282/comments",
        "api repos/YiCheng0608/stock-lab/issues/290/comments",
    ]


def test_close_task_refused_leaves_the_scratchpads_alone(scratch: Harness) -> None:
    """#472 (PR #485 review): a close refused on its checks (the PR is not merged) deletes
    no scratchpad and does not read the comments."""
    scratch.answer("gh_pr_list", [])
    result = scratch.close_task(scratch.extra, CLAUDE_CODE_SESSION_ID=S_SELF)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "未刪除任何東西" in result.stderr
    _assert_nothing_deleted(scratch)
    assert _scratch_steps(_json_line(result)) == []
    assert not [c for c in scratch.calls("gh") if "/comments" in c]
    for top in (scratch.hashed / S_ENG, scratch.other_project / S_HANDOVER):
        assert (top / "scratchpad" / "note.txt").is_file()
    assert (scratch.old / S_OLD / "scratchpad" / "note.txt").is_file()
    assert (scratch.outside / "keep.txt").is_file()
