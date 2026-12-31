"""tools/ops/monitor.sh and event_queue.py with fake orca and gh (Issue #316).

The harness is test_coordinator_scripts.py's: the scripts run from a copy in a
sandbox under tmp_path, the fakes record every call, the data directory is in
tmp_path. Each test runs ``monitor.sh --once`` with MONITOR_NOW, so one run is one
poll by a freshly started monitor: two runs in a row are a restart (AC-1).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone

import pytest

from test_coordinator_scripts import BASH, NOW, OPS, REPO_ID, ROOT, Harness, _ok

CI_RUN = "https://github.com/YiCheng0608/stock-lab/actions/runs/{}/job/{}"


def _pr(run: int = 1, conclusion: str = "SUCCESS", merge: str = "BLOCKED") -> dict:
    return {
        "number": 324,
        "title": "排程 wrapper 吸進 Python worker",
        "url": "https://github.com/YiCheng0608/stock-lab/pull/324",
        "isDraft": False,
        "headRefOid": "c" * 40,
        "mergeStateStatus": merge,
        "statusCheckRollup": [
            {
                "name": "required",
                "workflowName": "CI",
                "startedAt": "2026-10-25T11:00:00Z",
                "status": "COMPLETED",
                "conclusion": conclusion,
                "detailsUrl": CI_RUN.format(run, run * 10),
            }
        ],
        "labels": [],
    }


def _comment(
    id_: int, created: str, updated: str | None = None, body: str = "提問"
) -> dict:
    return {
        "id": id_,
        "issue_url": "https://api.github.com/repos/YiCheng0608/stock-lab/issues/316",
        "html_url": f"https://github.com/YiCheng0608/stock-lab/issues/316#issuecomment-{id_}",
        "created_at": created,
        "updated_at": updated or created,
        "body": body,
    }


def _worktrees(*branches: str) -> dict:
    return _ok(
        {
            "worktrees": [
                {"path": f"C:/wt/{b}", "branch": f"refs/heads/{b}", "id": b}
                for b in ("master", *branches)
            ]
        }
    )


@pytest.fixture
def mon(tmp_path) -> Harness:
    h = Harness(tmp_path)
    h.answer("gh_pr_list", [_pr()])
    h.answer("gh_comments", [_comment(9, "2026-10-25T11:50:00Z")])
    h.answer("orca_worktree_list", _worktrees("task/316-a", "task/313-b", "task/315-c"))
    h.answer("orca_terminal_wait", _ok({"wait": {"satisfied": True}}))
    h.answer("orca_terminal_send", _ok({"send": {}}))
    _coordinator(h, "2026-10-25T11:55:00Z")
    # No commitment yet; without the file monitor.log has a commitments_failed line (#1894).
    (h.data / "logs" / "commitments.jsonl").write_text("", "utf-8")
    return h


def _coordinator(h: Harness, written_at: str) -> None:
    (h.data / "logs" / "coordinator-heartbeat.json").write_text(
        json.dumps(
            {
                "session_id": "coord",
                "terminal_handle": "term_coord",
                "written_at": written_at,
            }
        ),
        encoding="utf-8",
    )


def _monitor(h: Harness, *args: str, at: int = NOW) -> subprocess.CompletedProcess:
    result = h.run("monitor.sh", "--once", *args, MONITOR_NOW=str(at))
    assert result.returncode == 0, result.stdout + result.stderr
    return result


def _rows(path) -> list[dict]:
    """The readable lines, as event_queue.py reads them: a partial line is skipped."""
    out = []
    for line in path.read_text("utf-8").splitlines() if path.exists() else []:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def _records(h: Harness, kind: str | None = None) -> list[dict]:
    rows = _rows(h.data / "logs" / "events.jsonl")
    return [r for r in rows if kind is None or r["type"] == kind]


def _ids(h: Harness) -> list[str]:
    return [e["id"] for e in _records(h, "event")]


def _sends(h: Harness) -> list[str]:
    return [c for c in h.calls("orca") if c.startswith("terminal send")]


def _gh_per_poll(h: Harness) -> int:
    return len(h.calls("gh"))


def _done(h: Harness, *targets: str) -> None:
    result = h.run(
        "patrol.sh",
        "--session-id",
        "coord",
        "--terminal",
        "term_coord",
        *(x for t in targets for x in ("--done", t)),
        PATROL_NOW=str(NOW + 120),
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_one_poll_records_each_event_once_and_wakes_once(mon: Harness) -> None:
    result = _monitor(mon)
    assert _ids(mon) == [
        "pr:324",
        f"ci:324:{'c' * 12}:1:success",
        "comment:9",
    ]
    assert len(_sends(mon)) == 1
    sent = (mon.fake / "sent_text.txt").read_text(encoding="utf-8")
    assert sent.startswith("有 3 個事件，請處理佇列：bash tools/ops/patrol.sh")
    assert "--terminal=term_coord" in _sends(mon)[0]
    assert "wake=sent terminal=term_coord" in result.stdout
    # The same answers polled again by a restarted monitor: nothing new, no wake.
    for minute in (1, 2):
        _monitor(mon, at=NOW + 60 * minute)
    assert len(_ids(mon)) == 3 and len(_sends(mon)) == 1


def test_a_restarted_monitor_does_not_wake_for_handled_events(mon: Harness) -> None:
    """AC-1: what the coordinator marked done never comes back after a restart."""
    _monitor(mon)
    _done(mon, "3")
    (mon.data / "logs" / "monitor-state.json").unlink()  # even the cursor is lost
    _monitor(mon, at=NOW + 180)
    assert len(_ids(mon)) == 3 and len(_sends(mon)) == 1
    out = mon.run(
        "patrol.sh",
        "--session-id",
        "coord",
        "--terminal",
        "term_coord",
        PATROL_NOW=str(NOW + 240),
    ).stdout
    assert "未處理事件：0 個" in out


def test_a_new_ci_run_is_a_new_event_and_an_edited_comment_is_not(mon: Harness) -> None:
    _monitor(mon)
    _done(mon, "3")
    mon.answer("gh_pr_list", [_pr(run=2, conclusion="FAILURE", merge="DIRTY")])
    mon.answer(
        "gh_comments",
        [
            _comment(
                9, "2026-10-25T11:50:00Z", "2026-10-25T12:01:00Z", body="改過的提問"
            )
        ],
    )
    _monitor(mon, at=NOW + 60)
    new = _ids(mon)[3:]
    assert [i.split(":")[0] for i in new] == ["ci", "merge"], new
    assert new == [f"ci:324:{'c' * 12}:2:failure", f"merge:324:{'c' * 12}:DIRTY"]
    assert len(_sends(mon)) == 2
    # The same failed run polled again: no event, no wake.
    _monitor(mon, at=NOW + 120)
    assert len(_ids(mon)) == 5 and len(_sends(mon)) == 2


def _check(name: str, run: int, status: str, conclusion: str = "") -> dict:
    return {
        "name": name,
        "workflowName": "CI",
        "startedAt": f"2026-10-25T11:{run:02d}:00Z",
        "status": status,
        "conclusion": conclusion,
        "detailsUrl": CI_RUN.format(run, run * 10 + len(name)),
    }


def test_a_red_text_check_alone_is_a_ci_event(mon: Harness) -> None:
    """#1758: the check `pr` has a workflow of its own and the merge needs it, so its red
    wakes the coordinator though CI is green; its green, or one still running, does not."""
    pr = _pr()

    def text(run: int, status: str, conclusion: str = "") -> dict:
        return {**_check("pr", run, status, conclusion), "workflowName": "PR"}

    def poll(minute: int, *checks: dict) -> list[str]:
        mon.answer(
            "gh_pr_list",
            [{**pr, "statusCheckRollup": [*pr["statusCheckRollup"], *checks]}],
        )
        _monitor(mon, at=NOW + 60 * minute)
        return [i for i in _ids(mon) if i.startswith("ci:")]

    green = f"ci:324:{'c' * 12}:1:success"
    red = f"ci:324:{'c' * 12}:41:failure"
    first = text(40, "COMPLETED", "SUCCESS")
    assert poll(0, first) == [green]
    assert poll(1, first, text(41, "IN_PROGRESS")) == [green]
    failed = text(41, "COMPLETED", "FAILURE")
    assert poll(2, first, failed) == [green, red]
    # Polled again, and once an edit turned it green: nothing new.
    assert poll(3, first, failed) == [green, red]
    assert poll(4, first, failed, text(42, "COMPLETED", "SUCCESS")) == [green, red]


def test_a_run_cancelled_by_a_newer_one_is_no_ci_result(mon: Harness) -> None:
    """PR #328, 2026-10-28: the push's first run was cancelled by the run of the PR
    edit, leaving required=FAILURE; the newer run lists its required job only once
    backend is done. Before the fix every poll recorded another "CI failure"."""
    pr = _pr()
    pr["statusCheckRollup"] = [
        _check("backend", 40, "COMPLETED", "CANCELLED"),
        _check("required", 40, "COMPLETED", "FAILURE"),
        _check("changes", 47, "COMPLETED", "SUCCESS"),
        _check("backend", 47, "IN_PROGRESS"),
    ]
    mon.answer("gh_pr_list", [pr])
    _monitor(mon)
    pr["statusCheckRollup"].append(_check("frontend", 47, "COMPLETED", "SUCCESS"))
    mon.answer("gh_pr_list", [pr])
    _monitor(mon, at=NOW + 60)
    assert not [i for i in _ids(mon) if i.startswith("ci:")]
    pr["statusCheckRollup"][3] = _check("backend", 47, "COMPLETED", "SUCCESS")
    pr["statusCheckRollup"].append(_check("required", 47, "IN_PROGRESS"))
    mon.answer("gh_pr_list", [pr])
    _monitor(mon, at=NOW + 120)
    assert not [i for i in _ids(mon) if i.startswith("ci:")]
    pr["statusCheckRollup"][-1] = _check("required", 47, "COMPLETED", "SUCCESS")
    mon.answer("gh_pr_list", [pr])
    for minute in (3, 4):
        _monitor(mon, at=NOW + 60 * minute)
    assert [i for i in _ids(mon) if i.startswith("ci:")] == [
        f"ci:324:{'c' * 12}:47:success"
    ]


# PR #842's head 1db353cd as gh pr view --json statusCheckRollup read it on 2026-11-19
# (#843): run 44524775078 (the higher id) was cancelled by concurrency, its required
# passed for the other run; run 44524774753 went on, with no required listed yet.
PR842 = json.loads(
    (
        ROOT / "backend" / "tests" / "fixtures" / "ci_runs" / "pr842_1db353cd.json"
    ).read_text(encoding="utf-8")
)["check_runs"]
PR842_CANCELLED, PR842_KEPT = 44524775078, 44524774753


def _pr842(runs=None, done: str | None = None, swap: bool = False) -> list[dict]:
    """PR #842's rollup in gh's shape. runs keeps only those run ids; done finishes the
    kept run (its jobs SUCCESS) with a required of that conclusion; swap exchanges the
    two run ids (the lower id cancelled)."""
    ids = {PR842_CANCELLED: PR842_KEPT, PR842_KEPT: PR842_CANCELLED} if swap else {}
    rows = [dict(c) for c in PR842 if not runs or c["run"] in runs]
    if done:
        for c in rows:
            if c["run"] == PR842_KEPT and c["status"] != "COMPLETED":
                c.update(status="COMPLETED", conclusion="SUCCESS")
        rows.append(
            {
                "name": "required",
                "run": PR842_KEPT,
                "status": "COMPLETED",
                "conclusion": done,
                "workflowName": "CI",
            }
        )
    return [
        {
            "name": c["name"],
            "workflowName": c["workflowName"],
            "status": c["status"],
            "conclusion": c["conclusion"],
            "detailsUrl": CI_RUN.format(ids.get(c["run"], c["run"]), i),
        }
        for i, c in enumerate(rows)
    ]


def _of(row: dict, run: int) -> bool:
    return f"/runs/{run}/" in row["detailsUrl"]


def _late_cancel(done: str | None = None) -> list[dict]:
    """PR #845 review 7010099051 建議 2: the run cancelled once only required was left;
    its other jobs passed and its required is CANCELLED."""
    rows = _pr842(done=done)
    for c in rows:
        if _of(c, PR842_CANCELLED):
            c["conclusion"] = "CANCELLED" if c["name"] == "required" else "SUCCESS"
    return rows


def _timed_out() -> list[dict]:
    """PR #845 review 7010099051 建議 1 and 3: a job of the kept run passed its
    timeout-minutes, which GitHub ends CANCELLED (run 40374422949's verify, 2026-10-26),
    and the kept run's required failed."""
    rows = _pr842(done="FAILURE")
    for c in rows:
        if _of(c, PR842_KEPT) and c["name"] == "docker":
            c["conclusion"] = "CANCELLED"
    return rows


def _gate_rerun() -> list[dict]:
    """PR #845 review 7010099051 建議 4: required failed and was re-run in the same run;
    the queued re-run (no time yet) is listed before the failure."""
    rows = _pr842(runs={PR842_KEPT}, done="FAILURE")
    failed = rows.pop()
    failed["startedAt"] = "2026-11-19T12:40:00Z"
    queued = {**failed, "status": "QUEUED", "conclusion": ""}
    queued["startedAt"] = "0001-01-01T00:00:00Z"
    return rows + [queued, failed]


def _patrol_ci(mon: Harness, at: int) -> str:
    out = mon.run(
        "patrol.sh",
        "--session-id",
        "coord",
        "--terminal",
        "term_coord",
        PATROL_NOW=str(at),
    ).stdout
    found = re.search(r"PR #324 ci=(\S+)", out)
    assert found, out
    return found.group(1)


def test_a_run_concurrency_cancelled_with_a_higher_id_is_no_ci_result(
    mon: Harness,
) -> None:
    """#843 AC-1, PR #842 on 2026-11-19: the cancelled run had the higher id and its
    required passed (#421), so monitor event 3830 said "CI success" while the kept run
    was still going. No CI event and ci=pending until the kept run's required is done;
    then the kept run's result."""
    pr = _pr()
    pr["statusCheckRollup"] = _pr842()
    mon.answer("gh_pr_list", [pr])
    _monitor(mon)
    assert not [i for i in _ids(mon) if i.startswith("ci:")]
    assert _patrol_ci(mon, NOW + 30) == "pending"
    pr["statusCheckRollup"] = _pr842(done="FAILURE")
    mon.answer("gh_pr_list", [pr])
    _monitor(mon, at=NOW + 60)
    assert [i for i in _ids(mon) if i.startswith("ci:")] == [
        f"ci:324:{'c' * 12}:{PR842_KEPT}:failure"
    ]
    assert _patrol_ci(mon, NOW + 90) == "failure"


@pytest.mark.parametrize(
    ("rollup", "result", "ci"),
    [
        (lambda: _pr842(), None, "pending"),
        (lambda: _pr842(done="SUCCESS"), (str(PR842_KEPT), "success"), "success"),
        (lambda: _pr842(done="FAILURE"), (str(PR842_KEPT), "failure"), "failure"),
        # #843 AC-2: the lower id cancelled, the higher one kept, as before the fix.
        (
            lambda: _pr842(done="SUCCESS", swap=True),
            (str(PR842_CANCELLED), "success"),
            "success",
        ),
        (lambda: _pr842(swap=True), None, "pending"),
        # #843 AC-2: one run only.
        (
            lambda: _pr842(runs={PR842_KEPT}, done="SUCCESS"),
            (str(PR842_KEPT), "success"),
            "success",
        ),
        (
            lambda: _pr842(runs={PR842_KEPT}, done="FAILURE"),
            (str(PR842_KEPT), "failure"),
            "failure",
        ),
        (lambda: _pr842(runs={PR842_KEPT}), None, "pending"),
        # Every run cancelled: the newest one's passed required is no success.
        (
            lambda: _pr842(runs={PR842_CANCELLED}),
            (str(PR842_CANCELLED), "cancelled"),
            "failure",
        ),
        (_late_cancel, None, "pending"),
        (
            lambda: _late_cancel(done="SUCCESS"),
            (str(PR842_KEPT), "success"),
            "success",
        ),
        # Both runs look cancelled: the one whose required failed is named.
        (_timed_out, (str(PR842_KEPT), "failure"), "failure"),
        (_gate_rerun, None, "pending"),
    ],
    ids=[
        "kept-going",
        "kept-success",
        "kept-failure",
        "lower-id-cancelled-success",
        "lower-id-cancelled-going",
        "one-run-success",
        "one-run-failure",
        "one-run-going",
        "all-cancelled",
        "late-cancel-kept-going",
        "late-cancel-kept-success",
        "kept-timed-out-failure",
        "required-rerun-queued",
    ],
)
def test_the_ci_result_and_ci_skip_a_run_concurrency_cancelled(
    rollup, result, ci
) -> None:
    """#843: event_queue.ci_result (the CI event) and check_state (patrol's ci=) read the
    run concurrency kept, whichever id is higher."""
    eq = _eq()
    rows = rollup()
    assert eq.ci_result(rows) == result
    assert sys.modules["coordinator_json"].check_state(rows) == ci


def test_the_comment_cursor_moves_only_with_what_was_read(mon: Harness) -> None:
    _monitor(mon)
    first = [c for c in mon.calls("gh") if c.startswith("api ")][0]
    assert "since=2026-10-25T11:00:00Z" in first  # first poll: one hour back
    mon.answer("gh_comments", [_comment(10, "2026-10-25T12:00:30Z")])
    (mon.fake / "gh_comments.fail").write_text("", encoding="utf-8")
    _monitor(mon, at=NOW + 60)
    (mon.fake / "gh_comments.fail").unlink()
    _monitor(mon, at=NOW + 120)
    since = [c for c in mon.calls("gh") if c.startswith("api ")]
    # Both later polls start one minute before the newest comment seen (11:50).
    assert all("since=2026-10-25T11:49:00Z" in c for c in since[1:]), since
    assert _ids(mon)[-1] == "comment:10"


def test_comments_older_than_the_first_poll_are_not_events(mon: Harness) -> None:
    mon.answer(
        "gh_comments",
        [_comment(8, "2026-10-20T00:00:00Z", "2026-10-25T11:58:00Z")],  # edited today
    )
    _monitor(mon)
    assert "comment:8" not in _ids(mon)


def test_a_poll_makes_at_most_two_gh_calls(mon: Harness) -> None:
    """The 5000/hour limit is shared: two gh calls a poll, polls 60 s apart."""
    before = 0
    for minute in range(3):
        _monitor(mon, at=NOW + 60 * minute)
        assert _gh_per_poll(mon) - before <= 2
        before = _gh_per_poll(mon)
    log = (mon.data / "logs" / "monitor.log").read_text(encoding="utf-8")
    assert log.count(" poll mode=wake gh_calls=2 ") == 3
    for interval in ("59", "0", "x"):
        result = mon.run("monitor.sh", "--once", "--interval", interval)
        assert result.returncode == 64 and not result.stdout


def test_record_only_never_wakes_or_comments(mon: Harness) -> None:
    (mon.data / "logs" / "coordinator-heartbeat.json").unlink()
    for minute in (0, 61, 62):
        result = _monitor(mon, "--record-only", at=NOW + 60 * minute)
    assert _sends(mon) == []
    assert not [c for c in mon.calls("gh") if c.startswith("issue ")]
    assert len(_ids(mon)) == 3
    assert not _records(mon, "wake") and not _records(mon, "stale")
    log = (mon.data / "logs" / "monitor.log").read_text(encoding="utf-8")
    assert log.count("wake=planned") == 1 and log.count("stale=planned") == 1
    assert "mode=record-only" in result.stdout + log


def test_no_heartbeat_for_an_hour_asks_the_user_once_on_1(mon: Harness) -> None:
    """The monitor comments "請開統籌" on #1; it never opens a session."""
    (mon.data / "logs" / "coordinator-heartbeat.json").unlink()
    mon.write(
        "gh_issue_comment.json", "https://github.com/x/issues/1#issuecomment-77\n"
    )
    _monitor(mon)
    assert _records(mon, "wake")[0]["ok"] is False and _sends(mon) == []
    _monitor(mon, at=NOW + 3540)  # 59 minutes: not yet
    assert not [c for c in mon.calls("gh") if c.startswith("issue ")]
    calls = _gh_per_poll(mon)
    _monitor(mon, at=NOW + 3600)
    comments = [c for c in mon.calls("gh") if c.startswith("issue comment 1 ")]
    assert len(comments) == 1 and _gh_per_poll(mon) - calls == 2  # PRs, the comment
    assert _records(mon, "stale") == [
        {
            "type": "stale",
            "at": "2026-10-25T13:00:00Z",
            "key": "heartbeat:none",
            "url": "https://github.com/x/issues/1#issuecomment-77",
        }
    ]
    _monitor(mon, at=NOW + 3660)
    assert len([c for c in mon.calls("gh") if c.startswith("issue ")]) == 1
    assert not [c for c in mon.calls("orca") if "create" in c]
    # A coordinator that patrols after the events arrived is alive: no comment.
    _coordinator(mon, "2026-10-25T13:05:00Z")
    _monitor(mon, at=NOW + 7200)
    assert len([c for c in mon.calls("gh") if c.startswith("issue ")]) == 1


def test_a_failed_wake_is_retried_after_ten_minutes(mon: Harness) -> None:
    """A now event (#711): the failed wake is tried again after ten minutes."""
    mon.answer("gh_comments", [_comment(9, "2026-10-25T11:50:00Z", body="review：可")])
    mon.answer("orca_terminal_send", {"ok": False, "error": "terminal busy"})
    _monitor(mon)
    _monitor(mon, at=NOW + 60)
    assert len(_sends(mon)) == 1
    mon.answer("orca_terminal_send", _ok({"send": {}}))
    _monitor(mon, at=NOW + 600)
    _monitor(mon, at=NOW + 660)
    assert len(_sends(mon)) == 2
    assert [(w["ok"], w["upto"]) for w in _records(mon, "wake")] == [
        (False, 0),
        (True, 3),
    ]


def test_a_busy_coordinator_terminal_is_not_woken(mon: Harness) -> None:
    """Review B1: the wake waits for tui-idle (GUARDRAILS #282); not idle, nothing is sent."""
    mon.answer("orca_terminal_wait", _ok({"wait": {"satisfied": False}}))
    result = _monitor(mon)
    waits = [c for c in mon.calls("orca") if c.startswith("terminal wait")]
    assert waits == [
        "terminal wait --terminal=term_coord --for tui-idle --timeout-ms 15000 --json"
    ]
    assert _sends(mon) == []
    assert "wake=failed(not_idle) terminal=term_coord" in result.stdout
    assert [(w["ok"], w["detail"]) for w in _records(mon, "wake")] == [
        (False, "not_idle")
    ]
    # A wait that answers nothing readable (orca gone, timed out) does not send either.
    mon.answer("orca_terminal_wait", {"ok": False, "error": "timeout"})
    _monitor(mon, at=NOW + 600)
    assert _sends(mon) == []
    # Idle at the retry ten minutes later: sent once, for all three events.
    mon.answer("orca_terminal_wait", _ok({"wait": {"satisfied": True}}))
    _monitor(mon, at=NOW + 1200)
    assert len(_sends(mon)) == 1
    assert [(w["ok"], w["upto"]) for w in _records(mon, "wake")][-1] == (True, 3)


# `orca terminal show` of an agent at a permission or trust menu (#720): agentWait, read
# from Orca's getTerminalInteractiveWait, is an object then.
AT_MENU = _ok({"terminal": {"handle": "term_coord", "agentWait": {"source": "hook"}}})
WAIT_TIMEOUT = {"ok": False, "error": {"code": "timeout", "message": "timeout"}}
REFUSED = {"ok": False, "error": {"code": "agent_prompt_blocked", "message": "x"}}


def _at_menu(h: Harness) -> None:
    h.answer("orca_terminal_wait", WAIT_TIMEOUT)
    h.answer("orca_terminal_show", AT_MENU)


@pytest.mark.parametrize("path", ["wait_timed_out", "send_refused"])
def test_a_coordinator_at_a_menu_is_prompt_blocked(mon: Harness, path: str) -> None:
    """#720 AC-2: the wait timed out with agentWait set (seen 2026-11-14 as not_idle),
    or the send refused with agent_prompt_blocked (was send_failed): prompt_blocked."""
    if path == "wait_timed_out":
        _at_menu(mon)
    else:
        mon.answer("orca_terminal_send", REFUSED)
    result = _monitor(mon)
    assert "wake=failed(prompt_blocked) terminal=term_coord" in result.stdout
    assert [(w["ok"], w["detail"]) for w in _records(mon, "wake")] == [
        (False, "prompt_blocked")
    ]
    shows = [c for c in mon.calls("orca") if c.startswith("terminal show")]
    if path == "wait_timed_out":
        assert _sends(mon) == []  # nothing typed into the menu
        assert shows == ["terminal show --terminal=term_coord --json"]
    else:
        assert shows == []


@pytest.mark.parametrize(
    "show",
    [
        _ok({"terminal": {"handle": "term_coord"}}),  # no agentWait (an Orca release)
        _ok({"terminal": {"handle": "term_coord", "agentWait": None}}),
        _ok({"terminal": {"handle": "term_coord", "agentWait": "permission"}}),
        {"ok": False, "error": {"code": "terminal_not_found"}},
        "not json",
    ],
)
def test_no_readable_agent_wait_is_not_idle_as_before(mon: Harness, show) -> None:
    """agentWait is not in Orca's docs (#720 決定): without an object there, a wait
    that timed out is not_idle, never a failed send."""
    mon.answer("orca_terminal_wait", WAIT_TIMEOUT)
    if show == "not json":
        mon.write("orca_terminal_show.json", "not json")
    else:
        mon.answer("orca_terminal_show", show)
    _monitor(mon)
    assert [w["detail"] for w in _records(mon, "wake")] == ["not_idle"]
    assert _sends(mon) == []


def _issue_comments(h: Harness) -> list[str]:
    return [c for c in h.calls("gh") if c.startswith("issue comment 1 ")]


def test_a_coordinator_at_a_menu_for_ten_minutes_is_reported_once_on_1(
    mon: Harness,
) -> None:
    """#720 AC-3: prompt_blocked wakes spanning 10 minutes, at least two: one #1 comment
    for that stop, none again while it lasts, and no 請開統籌 meanwhile."""
    mon.write(
        "gh_issue_comment.json", "https://github.com/x/issues/1#issuecomment-88\n"
    )
    # The body monitor.sh hands gh (--body-file in its work directory).
    work = (mon.data / "logs" / "monitor.lock").as_posix()
    body_copy = (mon.fake / "gh_issue_comment_body.txt").as_posix()
    mon.write(
        "gh_issue_comment.hook", f"cat '{work}'/work.*/comment.md >'{body_copy}'\n"
    )
    _at_menu(mon)
    for minute in range(10):  # an urgent event: a wake each poll, 9 minutes of them
        _monitor(mon, at=NOW + 60 * minute)
    assert _issue_comments(mon) == []
    _monitor(mon, at=NOW + 600)  # the wake that spans 10 minutes
    assert _issue_comments(mon) == []
    out = _monitor(mon, at=NOW + 660).stdout  # the next poll comments
    assert "stale=commented" in out and len(_issue_comments(mon)) == 1
    stale = _records(mon, "stale")
    assert [s["key"] for s in stale] == [
        "prompt_blocked:term_coord:2026-10-25T12:00:00Z"
    ]
    body = (mon.fake / "gh_issue_comment_body.txt").read_text(encoding="utf-8")
    assert body.startswith("待使用者：統籌停在確認框。統籌 terminal `term_coord`")
    assert "2026-10-25T12:00:00Z（台北 2026-10-25 20:00）" in body
    assert "事件 monitor `tools/ops/monitor.sh` 自動留言" in body
    # Still at the menu past the hour 請開統籌 waits for: nothing more on #1.
    for at in (NOW + 720, NOW + 3600, NOW + 3720):
        _monitor(mon, at=at)
    assert len(_issue_comments(mon)) == 1
    assert {w["detail"] for w in _records(mon, "wake")} == {"prompt_blocked"}


def test_a_stop_after_the_terminal_came_back_is_reported_again(mon: Harness) -> None:
    """#720 AC-3: back (a sent wake), then at a menu again: one more comment, its own."""
    mon.write(
        "gh_issue_comment.json", "https://github.com/x/issues/1#issuecomment-88\n"
    )
    _at_menu(mon)
    for at in (NOW, NOW + 600, NOW + 660):
        _monitor(mon, at=at)
    assert len(_issue_comments(mon)) == 1
    mon.answer("orca_terminal_wait", _ok({"wait": {"satisfied": True}}))
    assert "wake=sent" in _monitor(mon, at=NOW + 720).stdout
    _done(mon, "3")
    # A new urgent event, the terminal at a menu again.
    _at_menu(mon)
    mon.answer("gh_comments", [_comment(31, "2026-10-25T12:12:30Z")])
    for minute in range(13, 25):
        _monitor(mon, at=NOW + 60 * minute)
    assert [s["key"] for s in _records(mon, "stale")] == [
        "prompt_blocked:term_coord:2026-10-25T12:00:00Z",
        "prompt_blocked:term_coord:2026-10-25T12:13:00Z",
    ]
    assert len(_issue_comments(mon)) == 2


@pytest.mark.parametrize("stop", ["short", "one_wake", "heartbeat"])
def test_a_stop_under_the_threshold_is_not_reported(mon: Harness, stop: str) -> None:
    """#720 AC-3: under 10 minutes; one prompt_blocked wake however long ago (a now
    event, tried again only 10 minutes later, then sent); a coordinator heartbeat in
    or after the second of the last prompt_blocked wake (it is back): no comment."""
    _at_menu(mon)
    if stop == "short":
        for minute in range(10):
            _monitor(mon, at=NOW + 60 * minute)
        mon.answer("orca_terminal_wait", _ok({"wait": {"satisfied": True}}))
        _monitor(mon, at=NOW + 600)
        _monitor(mon, at=NOW + 660)
    elif stop == "one_wake":
        mon.answer(
            "gh_comments", [_comment(9, "2026-10-25T11:50:00Z", body="review：可")]
        )
        _monitor(mon)
        for minute in range(1, 10):
            _monitor(mon, at=NOW + 60 * minute)
        assert [w["detail"] for w in _records(mon, "wake")] == ["prompt_blocked"]
    else:
        for minute in range(11):
            _monitor(mon, at=NOW + 60 * minute)
        # In the second of the last prompt_blocked wake (times are whole seconds).
        _coordinator(mon, "2026-10-25T12:10:00Z")
        _monitor(mon, at=NOW + 660)
    assert _issue_comments(mon) == []
    assert _records(mon, "stale") == []


def test_a_record_after_a_partial_line_is_read_back(mon: Harness) -> None:
    """Review B2: a write cut off in the middle leaves a partial line; the next
    event, wake, stale and done records start on a new line and are read back."""
    logs = mon.data / "logs"
    events = logs / "events.jsonl"
    _monitor(mon)
    partial = '{"type": "event", "seq": 4, "id": "comm'

    def cut(path) -> None:
        with open(path, "a", encoding="utf-8", newline="\n") as handle:
            handle.write(partial)

    cut(events)
    mon.answer(
        "gh_comments",
        [_comment(301, "2026-10-25T12:00:10Z"), _comment(302, "2026-10-25T12:00:50Z")],
    )
    _monitor(mon, at=NOW + 120)
    assert _ids(mon)[-2:] == ["comment:301", "comment:302"]
    assert [e["seq"] for e in _records(mon, "event")] == [1, 2, 3, 4, 5]
    assert partial in events.read_text("utf-8").splitlines()
    out = mon.run(
        "patrol.sh",
        "--session-id",
        "coord",
        "--terminal",
        "term_coord",
        PATROL_NOW=str(NOW + 180),
    )
    assert "[4] comment #316" in out.stdout and "[5] comment #316" in out.stdout

    def queue(*args: str) -> None:
        result = subprocess.run(
            [sys.executable, str(mon.ops / "event_queue.py"), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert result.returncode == 0, result.stderr

    cut(events)
    queue("note-wake", logs.as_posix(), str(NOW + 240), "1", "term_coord", "sent")
    assert _records(mon, "wake")[-1]["at"] == "2026-10-25T12:04:00Z"
    cut(events)
    queue("note-stale", logs.as_posix(), str(NOW + 300), "heartbeat:x", "https://u")
    assert [r["key"] for r in _records(mon, "stale")] == ["heartbeat:x"]
    cut(logs / "events-done.jsonl")
    _done(mon, "comment:301")
    assert [r["ids"] for r in _rows(logs / "events-done.jsonl")] == [["comment:301"]]


def test_a_hung_gh_call_does_not_hold_up_the_poll(mon: Harness) -> None:
    """Review S1: each gh call ends within MONITOR_CALL_TIMEOUT; the poll goes on."""
    mon.write("gh_pr_list.sleep", "60")
    started = time.monotonic()
    result = mon.run(
        "monitor.sh", "--once", MONITOR_NOW=str(NOW), MONITOR_CALL_TIMEOUT="2"
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert time.monotonic() - started < 30
    assert (
        "prs=failed" in result.stdout
        and "gh_error=gh pr list: timeout 2s" in result.stdout
    )
    assert _ids(mon) == ["comment:9"]
    beat = json.loads((mon.data / "logs" / "monitor-heartbeat.json").read_text("utf-8"))
    assert beat["written_at"] == "2026-10-25T12:00:00Z" and beat["gh_failed_polls"] == 1
    # The calls line says so too (#1613).
    seconds, outcome = _calls(mon)["gh_pr_list"]
    assert outcome == "timeout" and 2 <= seconds < 15, (seconds, outcome)


def test_gh_failures_in_a_row_are_counted_in_the_heartbeat(mon: Harness) -> None:
    """Review S2: the heartbeat counts polls in a row with a failed gh call; the
    watchdog comments at 10 (test_watchdog). One good poll starts the count over."""
    beat_file = mon.data / "logs" / "monitor-heartbeat.json"
    mon.write("gh_comments.fail", "HTTP 401: Bad credentials\n")
    _monitor(mon)
    _monitor(mon, at=NOW + 60)
    beat = json.loads(beat_file.read_text("utf-8"))
    assert (beat["gh_failed_polls"], beat["gh_failed_since"]) == (
        2,
        "2026-10-25T12:00:00Z",
    )
    assert beat["gh_error"] == "gh api: HTTP 401: Bad credentials"
    out = mon.run(
        "patrol.sh",
        "--session-id",
        "coord",
        "--terminal",
        "term_coord",
        PATROL_NOW=str(NOW + 90),
    )
    assert "gh 連續 2 輪失敗：gh api: HTTP 401: Bad credentials" in out.stdout
    # Review S-c: the error is the failed call's own stderr, here none, not a warning
    # the poll's earlier call wrote.
    mon.write("gh_pr_list.stderr", "A new release of gh is available\n")
    mon.write("gh_comments.fail", "")
    _monitor(mon, at=NOW + 90)
    beat = json.loads(beat_file.read_text("utf-8"))
    assert (beat["gh_failed_polls"], beat["gh_error"]) == (3, "gh api: exit 1")
    (mon.fake / "gh_comments.fail").unlink()
    _monitor(mon, at=NOW + 120)
    beat = json.loads(beat_file.read_text("utf-8"))
    assert beat["gh_failed_polls"] == 0 and "gh_error" not in beat


def test_a_monitor_whose_lock_was_taken_over_stops_and_keeps_it(mon: Harness) -> None:
    """Review S3: while this monitor waits on a call, another takes the lock over; this
    one records nothing more and does not remove the other's lock."""
    lock = mon.data / "logs" / "monitor.lock"
    mon.write(
        "orca_worktree_list.hook",
        f'printf "1 other\\n" >"{(lock / "pid").as_posix()}"\n',
    )
    result = _monitor(mon)
    assert "lock_lost" in (mon.data / "logs" / "monitor.log").read_text("utf-8")
    assert _ids(mon) == [] and _sends(mon) == []
    assert (lock / "pid").read_text(encoding="utf-8") == "1 other\n", result.stdout


def test_a_monitor_taken_over_mid_poll_does_not_comment_again(mon: Harness) -> None:
    """Review S-a: monitor A hangs in gh pr list; B takes the lock over and comments
    "請開統籌" on #1. A, back from gh, stops before its own comment: one comment."""
    (mon.data / "logs" / "coordinator-heartbeat.json").unlink()
    mon.write(
        "gh_issue_comment.json", "https://github.com/x/issues/1#issuecomment-77\n"
    )
    _monitor(mon)
    # A's beat (MONITOR_NOW, 2026-10-25) is days old by the clock B reads: B takes over.
    # Taking over removes the lock directory; on Windows A's work directory, a file of
    # it open in A's gh call, stays: the hook puts it back.
    lock = (mon.data / "logs" / "monitor.lock").as_posix()
    mon.write(
        "gh_pr_list.hook",
        '[ -e "$FAKE_DIR/b_ran" ] && exit 0\n'
        'touch "$FAKE_DIR/b_ran"\n'
        f'read -r a _ <"{lock}/pid"\n'
        f'MONITOR_NOW={NOW + 3610} bash "{(mon.ops / "monitor.sh").as_posix()}" --once'
        ' >"$FAKE_DIR/b.out" 2>&1\n'
        f'mkdir -p "{lock}/work.$a"\n',
    )
    _monitor(mon, at=NOW + 3600)
    comments = [c for c in mon.calls("gh") if c.startswith("issue comment 1 ")]
    b_out = (mon.fake / "b.out").read_text(encoding="utf-8")
    assert len(comments) == 1, b_out
    assert "stale=commented" in b_out
    assert [r["key"] for r in _records(mon, "stale")] == ["heartbeat:none"]
    log = (mon.data / "logs" / "monitor.log").read_text(encoding="utf-8")
    # The calls line after each poll (#1613) is not what this test is about.
    events = [w for line in log.splitlines() if (w := line.split()[1]) != "calls"]
    # B: takes over, polls; A: stops before its comment.
    assert events[-4:] == ["lock_stale_removed", "start", "poll", "lock_lost"]


def _sleep_between_polls(h: Harness, script: str) -> None:
    """A fake sleep that runs `script` for the wait between polls (MONITOR_SLEEP="77"); a
    poll sleeps too while its listings run (#1829), so one is slow and that sleep is real.
    """
    h.write("orca_worktree_list.hook", "/bin/sleep 3\n")
    fake = h.bin / "sleep"
    fake.write_text(
        '#!/usr/bin/env bash\n[ "$1" = 77 ] || exec /bin/sleep "$@"\n' + script,
        encoding="utf-8",
        newline="\n",
    )
    fake.chmod(0o755)


def test_a_monitor_taken_over_between_polls_leaves_the_new_one_alone(
    mon: Harness,
) -> None:
    """Review S-a: the lock is taken over while A sleeps between polls. A's next poll
    stops at its start: no gh call, the new owner's lock and work directory stay."""
    lock = mon.data / "logs" / "monitor.lock"
    _sleep_between_polls(
        mon,
        f'printf "1 other\\n" >"{(lock / "pid").as_posix()}"\n'
        f'mkdir -p "{(lock / "work.1").as_posix()}"\n'
        f'touch "{(lock / "work.1" / "keep").as_posix()}"\n',
    )
    result = mon.run("monitor.sh", MONITOR_CALL_TIMEOUT="30", MONITOR_SLEEP="77")
    assert result.returncode == 0, result.stdout + result.stderr
    log = (mon.data / "logs" / "monitor.log").read_text(encoding="utf-8")
    assert [w for line in log.splitlines() if (w := line.split()[1]) != "calls"] == [
        "start",
        "poll",
        "lock_lost",
    ]
    assert _gh_per_poll(mon) == 2  # the first poll only
    assert (lock / "pid").read_text(encoding="utf-8") == "1 other\n"
    assert (lock / "work.1" / "keep").exists()


def test_slots_and_job_logs_become_events(mon: Harness) -> None:
    logs = mon.data / "logs"
    mon.answer("orca_worktree_list", _worktrees("task/316-a"))
    (logs / "daily-20261025.log").write_text(
        "===== 2026-10-25T19:45:00.1234567+08:00 end exit=0 seconds=900\n"
        "===== 2026-10-24T13:30:00Z end exit=0\n",  # before the first poll's look-back
        encoding="utf-8",
    )
    (logs / "news-20261025.log").write_text(
        "===== 2026-10-25T11:10:00Z end exit=0 news_llm_exit=0\n"
        "===== 2026-10-25T11:40:00Z end exit=0 news_llm_exit=1\n",
        encoding="utf-8",
    )
    _monitor(mon)
    events = {e["id"]: e for e in _records(mon, "event")}
    assert "job:daily-20261025.log:2026-10-25T19:45:00.1234567+08:00" in events
    assert "job:news-20261025.log:2026-10-25T11:40:00Z" in events
    assert not [i for i in events if "2026-10-24" in i or "11:10" in i]
    slots = [e for e in events.values() if e["kind"] == "slots"]
    assert [s["summary"] for s in slots] == ["task worktree 1 個（上限 3）：task/316-a"]
    # The same set of worktrees is not a new event; one more is.
    _monitor(mon, at=NOW + 60)
    mon.answer("orca_worktree_list", _worktrees("task/316-a", "task/317-d"))
    _monitor(mon, at=NOW + 120)
    assert len([e for e in _records(mon, "event") if e["kind"] == "slots"]) == 2


def test_a_closed_pr_is_an_event(mon: Harness) -> None:
    _monitor(mon)
    mon.answer("gh_pr_list", [])
    _monitor(mon, at=NOW + 60)
    assert _ids(mon)[-1] == "pr_gone:324"


def test_the_queue_format(mon: Harness) -> None:
    """AC-5: every line patrol.sh reads has the fields event_queue.py documents."""
    mon.answer("orca_worktree_list", _worktrees())
    _monitor(mon)
    _done(mon, "2")
    fields = {
        "event": {
            "type",
            "seq",
            "id",
            "kind",
            "detected_at",
            "at",
            "ref",
            "summary",
            "url",
        },
        "wake": {"type", "at", "ok", "terminal", "upto", "detail"},
    }
    rows = _records(mon)
    for row in rows:
        assert set(row) == fields[row["type"]] | _tier_field(row), row
    events = _records(mon, "event")
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
    assert len({e["id"] for e in events}) == len(events)
    assert {e["kind"] for e in events} == {"pr_opened", "ci", "comment", "slots"}
    assert all(e["detected_at"] == "2026-10-25T12:00:00Z" for e in events)
    done = [
        json.loads(x)
        for x in (mon.data / "logs" / "events-done.jsonl")
        .read_text("utf-8")
        .splitlines()
    ]
    assert [set(d) for d in done] == [{"type", "at", "session_id", "ids"}]
    assert done[0]["ids"] == [e["id"] for e in events[:2]]
    beat = json.loads((mon.data / "logs" / "monitor-heartbeat.json").read_text("utf-8"))
    assert beat["written_at"] == "2026-10-25T12:00:00Z" and beat["gh_calls"] == 2
    # A partial last line (a monitor killed mid-write) does not stop the readers.
    with open(mon.data / "logs" / "events.jsonl", "a", encoding="utf-8") as handle:
        handle.write('{"type": "event", "seq": 9')
    _monitor(mon, at=NOW + 60)
    assert (
        mon.run(
            "patrol.sh",
            "--session-id",
            "coord",
            "--terminal",
            "term_coord",
            PATROL_NOW=str(NOW + 120),
        ).returncode
        == 0
    )


def test_one_monitor_at_a_time(mon: Harness) -> None:
    logs = mon.data / "logs"
    # A live owner (the outer bash) with a fresh heartbeat keeps the lock.
    fresh = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    (logs / "monitor-heartbeat.json").write_text(json.dumps({"written_at": fresh}))
    result = mon.run_bash(
        'mkdir -p "$1/monitor.lock" && echo $$ >"$1/monitor.lock/pid" && bash "$2" --once',
        logs.as_posix(),
        (mon.ops / "monitor.sh").as_posix(),
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "monitor 已在執行" in result.stdout and mon.calls("gh") == []
    # A dead owner's lock is taken over, and the lock is gone after the run.
    (logs / "monitor.lock" / "pid").write_text("999999\n", encoding="utf-8")
    _monitor(mon)
    assert "lock_stale_removed" in (logs / "monitor.log").read_text(encoding="utf-8")
    assert not (logs / "monitor.lock").exists()


def test_compaction_hook_logs_each_compaction_time(tmp_path) -> None:
    """AC-4: <session>.log keeps one time per compaction next to the count, and which
    conversation compacted (#811): a subagent's input has the parent's session_id
    with agent_id and agent_type (the inputs as measured on Claude Code 2.1.325)."""
    h = Harness(tmp_path)
    hook = (h.ops / "compact_hook.sh").as_posix()
    base = {
        "session_id": "sess-9",
        "transcript_path": "C:\\x\\projects\\C--proj\\sess-9.jsonl",
        "cwd": "C:\\proj",
        "prompt_id": "p-1",
        "hook_event_name": "PreCompact",
        "custom_instructions": None,
    }
    sub = {"agent_id": "a345b3b2b5e3588b8", "agent_type": "general-purpose"}
    for at, extra in (
        (NOW, {**sub, "trigger": "auto"}),
        (NOW + 90, {"trigger": "manual"}),
        (NOW + 120, {"agent_id": "a/b", "agent_type": "x y", "trigger": "auto"}),
    ):
        result = h.run_bash(
            'printf \'%s\' "$2" | bash "$1"',
            hook,
            json.dumps({**base, **extra}),
            COMPACT_HOOK_NOW=str(at),
        )
        assert result.returncode == 0, result.stdout + result.stderr
    folder = h.data / "logs" / "compactions"
    assert (folder / "sess-9.count").read_text(encoding="utf-8") == "3\n"
    assert (folder / "sess-9.log").read_text(encoding="utf-8") == (
        "2026-10-25T12:00:00Z trigger=auto agent_id=a345b3b2b5e3588b8"
        " agent_type=general-purpose\n"
        "2026-10-25T12:01:30Z trigger=manual agent_id=none\n"
        "2026-10-25T12:02:00Z trigger=auto agent_id=unknown agent_type=unknown\n"
    )


def test_a_stop_file_ends_the_loop_after_its_poll(mon: Harness) -> None:
    logs = mon.data / "logs"
    stop = logs / "monitor.stop"
    stop.write_text("", encoding="utf-8")  # left for an earlier monitor: removed
    # The fake sleep asks the monitor to stop while it waits for the next poll.
    _sleep_between_polls(mon, f'touch "{stop.as_posix()}"\n')
    result = mon.run("monitor.sh", MONITOR_SLEEP="77")
    assert result.returncode == 0, result.stdout + result.stderr
    log = (logs / "monitor.log").read_text(encoding="utf-8")
    assert [w for line in log.splitlines() if (w := line.split()[1]) != "calls"] == [
        "stop_file_removed",
        "start",
        "poll",
        "stopped",
    ]
    assert not stop.exists() and not (logs / "monitor.lock").exists()


def _tier_field(row: dict) -> set[str]:
    """An event that wakes has a tier (#711), a quiet one a quiet reason instead."""
    if row.get("type") != "event":
        return set()
    return {"quiet"} if "quiet" in row else {"tier"}


# The scheduler container's layout (#338) ---------------------------------------------

# The fields of each queue record and of the heartbeat, as #316's monitor writes them.
FIELDS = {
    "event": {
        "type",
        "seq",
        "id",
        "kind",
        "detected_at",
        "at",
        "ref",
        "summary",
        "url",
    },
    "wake": {"type", "at", "ok", "terminal", "upto", "detail"},
    "stale": {"type", "at", "key", "url"},
}
BEAT_FIELDS = {"written_at", "pid", "mode", "gh_calls", "gh_failed_polls"}


def _container(h: Harness) -> tuple:
    """The queue on the host (bind mounted at /coordination; patrol.sh reads it as
    <STOCK_DATA_DIR>/logs on Windows), the job logs in the volume (the data dir)."""
    host = h.root / "host"
    queue = host / "logs"
    queue.mkdir(parents=True)
    for name in ("coordinator-heartbeat.json", "commitments.jsonl"):
        (h.data / "logs" / name).replace(queue / name)
    return host, queue


def _patrol(h: Harness, data, at: int) -> str:
    result = h.run(
        "patrol.sh",
        "--session-id",
        "coord",
        "--terminal",
        "term_coord",
        "--data-dir",
        data.as_posix(),
        PATROL_NOW=str(at),
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def test_the_container_monitor_writes_the_316_queue_where_patrol_reads_it(
    mon: Harness,
) -> None:
    """AC-2: queue and heartbeat in the host directory with #316's fields; the job logs
    stay in the volume, and patrol.sh prints their last lines from the monitor's state."""
    host, queue = _container(mon)
    volume = mon.data / "logs"
    (volume / "daily-20261025.log").write_text(
        "===== 2026-10-25T19:45:00+08:00 end exit=0 seconds=900\n", encoding="utf-8"
    )
    (volume / "watchdog.log").write_text(
        "2026-10-25T11:45:00Z schedules_ok | 排程正常\n", encoding="utf-8"
    )
    (volume / "coordinator-heartbeat.json").write_text("{}", encoding="utf-8")
    _monitor(mon, "--queue-dir", queue.as_posix())
    assert sorted(p.name for p in volume.iterdir()) == [
        "compactions",
        "coordinator-heartbeat.json",
        "daily-20261025.log",
        "watchdog.log",
    ]
    rows = _rows(queue / "events.jsonl")
    assert {r["type"] for r in rows} == {"event", "wake"}
    for row in rows:
        assert set(row) == FIELDS[row["type"]] | _tier_field(row), row
    assert [r["id"] for r in rows if r["type"] == "event"][-1] == (
        "job:daily-20261025.log:2026-10-25T19:45:00+08:00"
    )
    # The coordinator heartbeat of the queue directory names the terminal woken.
    assert "--terminal=term_coord" in _sends(mon)[0]
    beat = json.loads((queue / "monitor-heartbeat.json").read_text("utf-8"))
    assert set(beat) == BEAT_FIELDS
    out = _patrol(mon, host, NOW + 60)
    assert "未處理事件：4 個（seq 1～4）" in out
    assert (
        "排程 daily（monitor 2026-10-25T12:00:00Z）：daily-20261025.log"
        " ===== 2026-10-25T19:45:00+08:00 end exit=0 seconds=900" in out
    )
    assert "排程 news（monitor 2026-10-25T12:00:00Z）：沒有日誌" in out
    assert (
        "看門狗（monitor 2026-10-25T12:00:00Z）：2026-10-25T11:45:00Z schedules_ok"
        in out
    )
    assert (
        json.loads((queue / "coordinator-heartbeat.json").read_text("utf-8"))[
            "written_at"
        ]
        == "2026-10-25T12:01:00Z"
    )


def test_a_restarted_container_monitor_wakes_once_for_each_event(mon: Harness) -> None:
    """AC-1 in the container: each poll is a fresh monitor (serve starts monitor.sh
    --once every minute), so every poll after the first is a restart."""
    _, queue = _container(mon)
    for minute in range(3):
        _monitor(mon, "--queue-dir", queue.as_posix(), at=NOW + 60 * minute)
    assert len(_sends(mon)) == 1
    # The coordinator on Windows marks them done in its data dir: the bind mount.
    result = mon.run(
        "patrol.sh",
        "--session-id",
        "coord",
        "--terminal",
        "term_coord",
        "--data-dir",
        queue.parent.as_posix(),
        "--done",
        "3",
        PATROL_NOW=str(NOW + 210),
    )
    assert "標記已處理：3 個" in result.stdout, result.stdout + result.stderr
    assert (queue / "events-done.jsonl").exists()
    mon.answer(
        "gh_comments",
        [_comment(9, "2026-10-25T11:50:00Z"), _comment(11, "2026-10-25T12:04:00Z")],
    )
    _monitor(mon, "--queue-dir", queue.as_posix(), at=NOW + 300)
    _monitor(mon, "--queue-dir", queue.as_posix(), at=NOW + 360)
    assert [e["id"] for e in _rows(queue / "events.jsonl") if e["type"] == "event"][
        3:
    ] == ["comment:11"]
    assert len(_sends(mon)) == 2
    sent = (mon.fake / "sent_text.txt").read_text(encoding="utf-8")
    assert sent.startswith("有 1 個事件")


def _watchdog_refused(h: Harness, *stamps: tuple[str, str]) -> None:
    (h.data / "logs" / "watchdog.log").write_text(
        "".join(
            f"{at} gh_auth_failed exit=1 date={day} | GitHub 拒絕 gh 的認證\n"
            for at, day in stamps
        ),
        encoding="utf-8",
    )


def test_a_gh_refused_by_github_wakes_the_coordinator_once_a_taipei_day(
    mon: Harness,
) -> None:
    """Issue comment 6477434381: the watchdog's gh_auth_failed (#337) wakes the
    coordinator, who comments with its own gh; the monitor's own refused call is the
    same event. Once per Taipei day."""
    _watchdog_refused(mon, ("2026-10-25T11:45:00Z", "2026-10-25"))
    mon.answer("gh_comments", [])
    result = _monitor(mon)
    events = [e for e in _records(mon, "event") if e["kind"] == "gh_auth"]
    assert [(e["id"], e["at"]) for e in events] == [
        ("gh_auth:2026-10-25", "2026-10-25T11:45:00Z")
    ]
    assert "請用本機 gh 在 #1 留言" in events[0]["summary"]
    assert "wake=sent" in result.stdout and len(_sends(mon)) == 1
    # The monitor's own call refused the same Taipei day: not a second event.
    mon.write("gh_comments.fail", "HTTP 401: Bad credentials\n")
    _monitor(mon, at=NOW + 60)
    _watchdog_refused(
        mon,
        ("2026-10-25T11:45:00Z", "2026-10-25"),
        ("2026-10-25T12:15:00Z", "2026-10-25"),
    )
    _monitor(mon, at=NOW + 120)
    assert [e["id"] for e in _records(mon, "event") if e["kind"] == "gh_auth"] == [
        "gh_auth:2026-10-25"
    ]
    assert len(_sends(mon)) == 1
    # 16:00 UTC is the next Taipei day: the monitor's own refusal is a new event. (A
    # coordinator patrolling meanwhile, so no #1 comment takes the comments' call.)
    late = NOW + 4 * 3600
    _coordinator(mon, "2026-10-25T15:59:00Z")
    _monitor(mon, at=late)
    refused = [e for e in _records(mon, "event") if e["kind"] == "gh_auth"]
    assert [e["id"] for e in refused] == ["gh_auth:2026-10-25", "gh_auth:2026-10-26"]
    assert (
        "GitHub 拒絕 monitor 的 gh（gh api: HTTP 401: Bad credentials）"
        in refused[1]["summary"]
    )
    assert len(_sends(mon)) == 2
    # A network error is not a refusal (the watchdog's rule, gh_auth.sh).
    mon.write("gh_comments.fail", "error connecting to api.github.com\n")
    _coordinator(mon, "2026-10-26T15:59:00Z")
    _monitor(mon, at=late + 86400)
    assert len([e for e in _records(mon, "event") if e["kind"] == "gh_auth"]) == 2


def test_the_waker_is_one_command_and_none_leaves_the_wake_out(mon: Harness) -> None:
    """The wake goes through --waker (orca_wake.sh by default): exit 0 sent, 3 not
    idle, else failed. With none the monitor records events only, and the #1 comment
    still goes out: another waker wakes the coordinator (#338, B1)."""
    waker = mon.root / "waker.sh"
    calls = mon.fake / "waker_calls.log"
    waker.write_text(
        f'printf "%s|%s\\n" "$1" "$2" >>"{calls.as_posix()}"\n'
        f'exit "$(cat "{(mon.fake / "waker_exit").as_posix()}")"\n',
        encoding="utf-8",
        newline="\n",
    )
    mon.write("waker_exit", "3")
    result = _monitor(mon, "--waker", waker.as_posix())
    assert "wake=failed(not_idle) terminal=term_coord" in result.stdout
    mon.write("waker_exit", "0")
    _monitor(mon, "--waker", waker.as_posix(), at=NOW + 600)
    assert (
        calls.read_text("utf-8").splitlines()
        == [
            "term_coord|有 3 個事件，請處理佇列：bash tools/ops/patrol.sh（處理完以 --done 標記）"
        ]
        * 2
    )
    assert [(w["ok"], w["detail"]) for w in _records(mon, "wake")] == [
        (False, "not_idle"),
        (True, "sent"),
    ]
    # The monitor's own orca terminal call is the engineer terminals' list (#873): the
    # wait and the send are the waker's alone.
    assert not [
        c
        for c in mon.calls("orca")
        if c.startswith("terminal") and c != "terminal list --json"
    ]

    other = Harness(mon.root / "none")
    other.answer("gh_pr_list", [_pr()])
    other.write(
        "gh_issue_comment.json", "https://github.com/x/issues/1#issuecomment-5\n"
    )
    result = _monitor(other, "--waker", "none", "--orca", "none")
    assert "wake=deferred" in result.stdout and "worktrees=skipped" in result.stdout
    assert other.calls("orca") == [] and not _records(other, "wake")
    _monitor(other, "--waker", "none", "--orca", "none", at=NOW + 3600)
    assert [r["key"] for r in _records(other, "stale")] == ["heartbeat:none"]


def test_a_lock_of_another_host_holds_while_its_monitor_beats(mon: Harness) -> None:
    """A pid of another container (PID namespace) says nothing here: such a lock holds
    while its monitor beat within three polls; a recreated container takes over after."""
    logs = mon.data / "logs"
    (logs / "monitor.lock").mkdir()
    (logs / "monitor.lock" / "pid").write_text(
        "1 123 0123456789ab\n", encoding="utf-8", newline="\n"
    )
    beat = logs / "monitor-heartbeat.json"
    now = int(time.time())

    def beat_at(age: int) -> None:
        at = datetime.fromtimestamp(now - age, tz=timezone.utc)
        beat.write_text(json.dumps({"written_at": f"{at:%Y-%m-%dT%H:%M:%SZ}"}), "utf-8")

    beat_at(170)
    result = mon.run("monitor.sh", "--once")
    assert "monitor 已在 0123456789ab 執行（pid 1）" in result.stdout
    assert mon.calls("gh") == []
    beat_at(190)
    result = mon.run("monitor.sh", "--once")
    assert result.returncode == 0 and len(mon.calls("gh")) == 2
    log = (logs / "monitor.log").read_text("utf-8")
    assert "lock_stale_removed mode=wake pid=1 host=0123456789ab beat_age_s=" in log
    assert not (logs / "monitor.lock").exists()


def _section(text: str, heading: str) -> str:
    start = text.index(f"\n## {heading}\n")
    end = text.find("\n## ", start + 1)
    return text[start : end if end > 0 else None]


def test_the_coordinator_keeps_no_polling_of_its_own() -> None:
    """AC-2: the handbook's 統籌 session (with the handoff text) and 無人值守運作 no
    longer tell the coordinator to keep a GitHub watch or a patrol cron. The handoff text
    is in 開啟命令 of the reference since #850, so that section is read too."""
    text = (ROOT / "docs" / "COORDINATOR.md").read_text(encoding="utf-8")
    reference = (ROOT / "docs" / "ops" / "COORDINATOR_REFERENCE.md").read_text(
        encoding="utf-8"
    )
    sections = {
        heading: _section(text, heading) for heading in ("統籌 session", "無人值守運作")
    }
    sections["開啟命令"] = _section(reference, "開啟命令")
    assert "接手文固定如下" in sections["開啟命令"]
    for heading, section in sections.items():
        for word in ("監看", "巡檢 cron", "定時巡檢", "cron"):
            assert word not in section, (heading, word)
        assert "patrol.sh" in section


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (None, "none"),
        ('{"written_at": "2026-10-25T11:50:00Z"}', "ok 600"),
        ('{"written_at": "2026-10-25T11:49:59Z"}', "stale 601 2026-10-25T11:49:59Z"),
        ('{"written_at": "2026-10-25T19:51:00+08:00"}', "ok 540"),
        ("{", "unreadable"),
        ('{"pid": 1}', "unreadable"),
        (
            '{"written_at": "2026-10-25T11:59:00Z", "gh_failed_polls": 9}',
            "ok 60",
        ),
        (
            '{"written_at": "2026-10-25T11:59:00Z", "gh_failed_polls": 10,'
            ' "gh_failed_since": "2026-10-25T11:50:00Z", "gh_error": "HTTP 401: `x`"}',
            "gh_failed 10 2026-10-25T11:50:00Z HTTP 401: 'x'",
        ),
    ],
    ids=[
        "no-monitor",
        "ten-minutes",
        "past-ten-minutes",
        "offset",
        "partial",
        "no-time",
        "nine-gh-failures",
        "ten-gh-failures",
    ],
)
def test_the_watchdog_reads_the_monitor_heartbeat(tmp_path, content, expected) -> None:
    """AC-3: more than 10 minutes without a poll is a stop; no file is no monitor yet."""
    path = tmp_path / "monitor-heartbeat.json"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "tools" / "ops" / "watchdog_helper.py"),
            "monitor-beat",
            str(path),
            str(NOW),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == expected


# --- #440: events queued without waking the coordinator ----------------------------
# The coordinator's own comments (comment.sh marks them), a PR leaving the open list and a
# CLEAN or UNSTABLE merge state seen with its head's CI result are written to the queue
# with a "quiet" reason: patrol.sh lists them, but they are not pending, wake nobody and
# do not count for the hour before the #1 comment.

MARK = "<!-- stock-lab:coordinator -->"
HEAD = "c" * 12


def _patrol_here(h: Harness, at: int = NOW + 120) -> str:
    result = h.run(
        "patrol.sh",
        "--session-id",
        "coord",
        "--terminal",
        "term_coord",
        PATROL_NOW=str(at),
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def _events(h: Harness) -> dict:
    return {e["id"]: e for e in _records(h, "event")}


def _sent(h: Harness) -> str:
    return (h.fake / "sent_text.txt").read_text(encoding="utf-8")


def test_coordinator_comments_and_gone_prs_are_queued_without_a_wake(
    mon: Harness,
) -> None:
    """AC-1: a marked comment and pr_gone are in events.jsonl, not pending, no wake."""
    _monitor(mon)
    _done(mon, "3")
    mon.answer("gh_pr_list", [])
    mon.answer(
        "gh_comments",
        [
            _comment(9, "2026-10-25T11:50:00Z"),
            # GitHub hands bodies back with CRLF.
            _comment(10, "2026-10-25T12:00:30Z", body=f"決定：照做。\r\n\r\n{MARK}"),
        ],
    )
    result = _monitor(mon, at=NOW + 60)
    events = _events(mon)
    assert events["pr_gone:324"]["quiet"] == "pr_gone"
    assert events["comment:10"]["quiet"] == "coordinator_comment"
    assert events["comment:10"]["summary"] == "決定：照做。"
    for e in events.values():
        assert set(e) == FIELDS["event"] | ({"quiet"} if "quiet" in e else {"tier"}), e
    assert "new=2 pending=0 unnotified=0 wake=0" in result.stdout
    assert len(_sends(mon)) == 1 and len(_records(mon, "wake")) == 1
    out = _patrol_here(mon)
    assert "未處理事件：0 個" in out
    assert "不喚醒的事件：2 個（seq 4～5" in out
    assert "  [4] pr_gone PR #324" in out and "  [5] comment #316" in out
    # --done covers them as well; then they are not listed any more.
    _done(mon, "5")
    assert "不喚醒的事件" not in _patrol_here(mon, NOW + 180)
    # Comments without the mark as their last line wake as before (engineers, the user);
    # a 回報 with the next wake (#711), here the 決定 without the mark.
    mon.answer(
        "gh_comments",
        [
            _comment(11, "2026-10-25T12:03:00Z", body="回報：PR 已開"),
            _comment(12, "2026-10-25T12:03:10Z", body=f"決定：引用 {MARK} 之後還有字"),
        ],
    )
    _monitor(mon, at=NOW + 240)
    assert "quiet" not in _events(mon)["comment:11"]
    assert "quiet" not in _events(mon)["comment:12"]
    assert len(_sends(mon)) == 2 and _sent(mon).startswith("有 2 個事件")


@pytest.mark.parametrize(
    ("merge", "quiet"),
    [("CLEAN", True), ("UNSTABLE", True), ("DIRTY", False), ("BEHIND", False)],
)
def test_a_merge_state_seen_with_its_ci_result_wakes_only_when_it_needs_work(
    mon: Harness, merge: str, quiet: bool
) -> None:
    """AC-1: CLEAN／UNSTABLE with the head's CI result add nothing; DIRTY／BEHIND do."""
    _monitor(mon)
    _done(mon, "3")
    mon.answer("gh_pr_list", [_pr(run=2, merge=merge)])
    _monitor(mon, at=NOW + 60)
    events = _events(mon)
    assert "quiet" not in events[f"ci:324:{HEAD}:2:success"]
    assert events[f"merge:324:{HEAD}:{merge}"].get("quiet") == (
        "merge_with_ci" if quiet else None
    )
    assert len(_sends(mon)) == 2
    assert _sent(mon).startswith(f"有 {1 if quiet else 2} 個事件")


def test_a_merge_state_that_changes_after_the_ci_result_wakes(mon: Harness) -> None:
    _monitor(mon)  # CI success, BLOCKED
    _done(mon, "3")
    mon.answer("gh_pr_list", [_pr(merge="CLEAN")])
    _monitor(mon, at=NOW + 60)
    assert "quiet" not in _events(mon)[f"merge:324:{HEAD}:CLEAN"]
    assert len(_sends(mon)) == 2 and _sent(mon).startswith("有 1 個事件")


def test_quiet_events_do_not_ask_the_user_for_a_coordinator(mon: Harness) -> None:
    """AC-1: an hour after a quiet event, with no heartbeat since, nothing on #1."""
    _monitor(mon)
    _done(mon, "3")  # heartbeat 12:02
    mon.answer("gh_pr_list", [])
    _monitor(mon, at=NOW + 180)
    for minute in (64, 65):
        _monitor(mon, at=NOW + 60 * minute)
    assert not [c for c in mon.calls("gh") if c.startswith("issue ")]
    assert not _records(mon, "stale")


def test_a_quiet_event_does_not_bring_a_failed_wake_forward(mon: Harness) -> None:
    """A failed wake is retried after ten minutes; a quiet event does not retry it now."""
    mon.answer("gh_comments", [_comment(9, "2026-10-25T11:50:00Z", body="review：可")])
    mon.answer("orca_terminal_send", {"ok": False, "error": "terminal busy"})
    _monitor(mon)
    mon.answer("gh_pr_list", [])
    _monitor(mon, at=NOW + 60)
    assert len(_sends(mon)) == 1
    mon.answer("orca_terminal_send", _ok({"send": {}}))
    _monitor(mon, at=NOW + 600)
    assert len(_sends(mon)) == 2 and _sent(mon).startswith("有 3 個事件")


def test_events_queued_before_440_are_read_as_they_were(mon: Harness) -> None:
    """AC-4: old lines have no quiet field; they stay pending and are not rewritten."""
    old = [
        {
            "type": "event",
            "seq": 1,
            "id": "pr_gone:300",
            "kind": "pr_gone",
            "detected_at": "2026-10-25T11:00:00Z",
            "at": None,
            "ref": "PR #300",
            "summary": "已不在 open PR（合併或關閉）",
            "url": "",
        },
        {
            "type": "event",
            "seq": 2,
            "id": "comment:5",
            "kind": "comment",
            "detected_at": "2026-10-25T11:00:00Z",
            "at": "2026-10-25T10:59:00Z",
            "ref": "#316",
            "summary": "決定：照做。",
            "url": "",
        },
        {
            "type": "wake",
            "at": "2026-10-25T11:00:00Z",
            "ok": True,
            "terminal": "term_coord",
            "upto": 2,
            "detail": "sent",
        },
    ]
    events_file = mon.data / "logs" / "events.jsonl"
    text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in old)
    events_file.write_text(text, encoding="utf-8", newline="\n")
    assert "未處理事件：2 個（seq 1～2）" in _patrol_here(mon, NOW)
    _monitor(mon, at=NOW + 60)
    assert events_file.read_text(encoding="utf-8").startswith(text)
    assert [e["seq"] for e in _records(mon, "event")] == [1, 2, 3, 4, 5]
    assert "未處理事件：5 個（seq 1～5）" in _patrol_here(mon)


# --- #440: comment.sh, the coordinator's comment tool --------------------------------


def _comment_tool(h: Harness, *args: str, body: str | None = None):
    shutil.copyfile(OPS / "comment.sh", h.ops / "comment.sh")
    if body is not None:
        (h.root / "body.md").write_text(body, encoding="utf-8", newline="\n")
        args = (*args, "--body-file", (h.root / "body.md").as_posix())
    return h.run("comment.sh", *args)


COMMENT_URL = "https://github.com/YiCheng0608/stock-lab/issues/440#issuecomment-77"


def test_the_comment_tool_marks_the_body_and_prints_the_url(mon: Harness) -> None:
    """AC-2: the body sent ends with the mark; the comment URL is printed."""
    mon.answer("gh_comments", {"id": 77, "html_url": COMMENT_URL})
    mon.write("gh_comments.hook", 'cat >"$FAKE_DIR/posted.json"\n')
    body = '決定：照 A 做。\n\n- 引號 "x"、$HOME、`code`、反斜線 \\n\n'
    result = _comment_tool(mon, "440", body=body)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout == COMMENT_URL + "\n"
    assert mon.calls("gh") == [
        "api repos/YiCheng0608/stock-lab/issues/440/comments --method POST --input -"
    ]
    posted = json.loads((mon.fake / "posted.json").read_text(encoding="utf-8"))
    assert posted == {"body": body.rstrip() + "\n\n" + MARK}
    # A body that already ends with the mark is not marked twice.
    (mon.root / "again.md").write_text(posted["body"], encoding="utf-8")
    again = mon.run(
        "comment.sh", "440", "--body-file", (mon.root / "again.md").as_posix()
    )
    assert again.returncode == 0, again.stderr
    reposted = json.loads((mon.fake / "posted.json").read_text(encoding="utf-8"))
    assert reposted == posted
    # What it posted comes back to the monitor as a quiet event.
    mon.answer(
        "gh_comments",
        [{**_comment(77, "2026-10-25T11:58:00Z"), "body": posted["body"]}],
    )
    _monitor(mon)
    assert _events(mon)["comment:77"]["quiet"] == "coordinator_comment"


@pytest.mark.parametrize(
    ("raw", "posted"),
    [
        ("\ufeff決定：x\r\n\r\n第二行".encode(), "決定：x\n\n第二行"),
        ("回報：沒有結尾換行".encode(), "回報：沒有結尾換行"),
        (f"決定：x\r\n\r\n{MARK}\r\n".encode(), "決定：x"),
    ],
    ids=["bom-crlf-no-final-newline", "no-final-newline", "marked-crlf"],
)
def test_the_comment_tool_reads_bom_crlf_and_a_missing_final_newline(
    mon: Harness, raw: bytes, posted: str
) -> None:
    """AC-2: whatever editor wrote the body, the mark is its last line, once."""
    mon.answer("gh_comments", {"id": 77, "html_url": COMMENT_URL})
    mon.write("gh_comments.hook", 'cat >"$FAKE_DIR/posted.json"\n')
    (mon.root / "raw.md").write_bytes(raw)
    result = _comment_tool(mon, "440", "--body-file", (mon.root / "raw.md").as_posix())
    assert result.returncode == 0, result.stdout + result.stderr
    body = json.loads((mon.fake / "posted.json").read_text(encoding="utf-8"))["body"]
    assert body == posted + "\n\n" + MARK


def test_a_failed_comment_exits_non_zero_without_a_url(mon: Harness) -> None:
    """AC-2: gh fails, the tool exits 1 and prints no URL."""
    mon.write("gh_comments.fail", "HTTP 502: Bad Gateway\n")
    result = _comment_tool(mon, "440", body="回報：x\n")
    assert result.returncode == 1
    assert result.stdout == ""
    assert "HTTP 502" in result.stderr
    # gh answered but with no URL: the comment may be posted, say so and fail.
    (mon.fake / "gh_comments.fail").unlink()
    mon.answer("gh_comments", {"message": "?"})
    result = mon.run(
        "comment.sh", "440", "--body-file", (mon.root / "body.md").as_posix()
    )
    assert result.returncode == 1 and result.stdout == ""
    assert "html_url" in result.stderr


@pytest.mark.parametrize(
    ("args", "body"),
    [
        (("44a",), "回報：x\n"),
        (("440",), None),
        (("440",), " \n"),
        (("440", "--body-file"), None),
        (("440",), f"{MARK}\n"),
    ],
    ids=["not-a-number", "no-body-file", "empty-body", "no-value", "mark-only"],
)
def test_the_comment_tool_refuses_bad_arguments_before_gh(
    mon: Harness, args: tuple, body: str | None
) -> None:
    result = _comment_tool(mon, *args, body=body)
    assert result.returncode == 64, result.stdout + result.stderr
    assert result.stdout == "" and mon.calls("gh") == []


def test_the_comment_tool_refuses_an_unmasked_fugle_quote_before_gh(
    mon: Harness,
) -> None:
    """#834 AC-2: a body with a Fugle quote exits 65 without gh and without the quote in
    what it prints; the masked body is posted."""
    mon.answer("gh_comments", {"id": 77, "html_url": COMMENT_URL})
    mon.write("gh_comments.hook", 'cat >"$FAKE_DIR/posted.json"\n')
    raw = "回報：dry-run\n\n2618 觸及規則進場價 47.75（10:03 前後；10:02:41 成交 47.80）\n"
    result = _comment_tool(mon, "440", body=raw)
    assert result.returncode == 65, result.stdout + result.stderr
    assert result.stdout == "" and mon.calls("gh") == []
    assert ":3: template:trade" in result.stderr and "47.80" not in result.stderr
    masked = raw.replace("10:02:41 成交 47.80", "<時間> 成交 <價>")
    result = _comment_tool(mon, "440", body=masked)
    assert result.returncode == 0, result.stdout + result.stderr
    posted = json.loads((mon.fake / "posted.json").read_text(encoding="utf-8"))
    assert posted["body"].startswith(masked.rstrip())
    # The check cannot run (no quote_guard.py): refused as well, exit 2.
    (mon.ops / "quote_guard.py").unlink()
    result = _comment_tool(mon, "440", body=masked)
    assert result.returncode == 2 and mon.calls("gh") == [
        "api repos/YiCheng0608/stock-lab/issues/440/comments --method POST --input -"
    ]


def _set_outbound_checks(h: Harness, names: list) -> None:
    config = json.loads((h.ops / "workflow.json").read_text(encoding="utf-8"))
    config["outbound_checks"] = names
    (h.ops / "workflow.json").write_text(json.dumps(config), encoding="utf-8")


@pytest.mark.parametrize(
    ("source", "reason"),
    [
        (None, "broken_check.py 不存在"),
        ("raise RuntimeError('boom at import')\n", "boom at import"),
        (
            'NAME = "x"\nREFUSAL = {"comment": "x"}\n'
            "def hits(text):\n    raise ValueError('boom in hits')\n",
            "boom in hits",
        ),
        (
            'NAME = "x"\nREFUSAL = {"comment": "x"}\n'
            "def hits(text):\n    return 'not a list'\n",
            "回傳格式不對",
        ),
        (
            # Not an Exception: Python's own exit 1 with a traceback and no refusal.
            'NAME = "x"\nREFUSAL = {"comment": "x"}\nclass Boom(BaseException):\n'
            "    pass\ndef hits(text):\n    raise Boom('boom outside Exception')\n",
            "boom outside Exception",
        ),
    ],
    ids=["missing", "import-error", "raises", "bad-answer", "base-exception"],
)
def test_the_comment_tool_refuses_when_an_outbound_check_cannot_run(
    mon: Harness, source: str | None, reason: str
) -> None:
    """#1465 AC-3: a check set in workflow.json that is missing, fails to import, raises
    or answers in another shape: exit 2 with the reason, gh never called."""
    _set_outbound_checks(mon, ["broken_check", "quote_guard"])
    if source is not None:
        (mon.ops / "broken_check.py").write_text(source, encoding="utf-8")
    result = _comment_tool(mon, "440", body="回報：x\n")
    assert result.returncode == 2, result.stdout + result.stderr
    assert result.stdout == "" and mon.calls("gh") == []
    assert reason in result.stderr and "沒有送出" in result.stderr


def test_the_comment_tool_posts_with_no_outbound_check_and_says_so(
    mon: Harness,
) -> None:
    """#1465 AC-3: with outbound_checks empty the body goes out, and stderr says so."""
    mon.answer("gh_comments", {"id": 77, "html_url": COMMENT_URL})
    _set_outbound_checks(mon, [])
    result = _comment_tool(mon, "440", body="回報：x\n")
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip() == COMMENT_URL
    assert "沒有設定出站內容檢查" in result.stderr


def test_a_message_that_points_to_the_setup_heading_names_it_word_for_word() -> None:
    """#448: the messages said "docs/ops/SETUP.md claude 與 gh 認證", a title nobody
    could search for. Every mention of docs/ops/SETUP.md in what the monitor queues
    and in the watchdog's comments is followed by a heading of that file, in 「」."""
    setup = (ROOT / "docs" / "ops" / "SETUP.md").read_text(encoding="utf-8")
    headings = {
        line[3:].strip() for line in setup.splitlines() if line.startswith("## ")
    }
    assert "容器內的 claude 與 gh 認證（.env）" in headings
    mentions = 0
    for path in (OPS / "event_queue.py", OPS / "watchdog.sh"):
        text = path.read_text(encoding="utf-8")
        for found in re.finditer(r"docs/ops/SETUP\.md(?:「([^」]*)」)?", text):
            mentions += 1
            assert found.group(1) in headings, (
                f"{path.name}: {text[found.start() : found.start() + 60]!r} "
                "is not followed by a heading of docs/ops/SETUP.md"
            )
    assert mentions >= 2, "the mentions of docs/ops/SETUP.md were not found"


# Engineer sessions: the turn hook's state files (#595) --------------------------------

ENG = "bbbbbbbb-2222-4222-8222-222222222222"


def _session_state(h: Harness, minutes_ago: float, **fields) -> dict:
    """A state file as tools/ops/turn_hook.cjs writes it, ended MINUTES_AGO before NOW."""
    folder = h.data / "logs" / "sessions"
    folder.mkdir(parents=True, exist_ok=True)
    doc = {
        "session_id": ENG,
        "issue": 316,
        "branch": "task/316-a",
        "cwd": "C:/wt/task/316-a",
        "state": "stopped",
        "ended_at": datetime.fromtimestamp(
            NOW - int(minutes_ago * 60), tz=timezone.utc
        ).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "commented": False,
        "last_message": "照規則我不會自己重開，要你決定。" + "背景 shell 被收掉。" * 30,
        "background_tasks": 0,
        **fields,
    }
    (folder / f"{ENG}.json").write_text(
        json.dumps(doc, ensure_ascii=False), encoding="utf-8"
    )
    return doc


def _engineer_events(h: Harness) -> list[dict]:
    return [
        e
        for e in _records(h, "event")
        if e["kind"] in ("engineer_waiting", "engineer_ended", "engineer_failed")
    ]


def test_a_turn_stopped_without_a_comment_for_31_minutes_wakes_the_coordinator(
    mon: Harness,
) -> None:
    """AC-3 evidence 2 (#595): stopped, no comment: 29 minutes later no event; 31 minutes
    later one engineer_waiting event, batch since #711: it wakes the coordinator once it
    has waited 15 minutes; the same ended_at polled again is not recorded twice; working
    after it: nothing new."""
    _monitor(mon)  # the PR and comment events of the fixture, handled first
    _done(mon, str(len(_records(mon, "event"))))
    sends = len(_sends(mon))
    doc = _session_state(mon, 29)
    _monitor(mon, at=NOW)
    assert _engineer_events(mon) == []
    out = _monitor(mon, at=NOW + 120).stdout  # 31 minutes after ended_at
    (event,) = _engineer_events(mon)
    assert event["id"] == f"engineer_waiting:{ENG}:{doc['ended_at']}"
    assert event["kind"] == "engineer_waiting" and event["ref"] == "#316"
    assert event["at"] == doc["ended_at"]
    assert event["url"] == "https://github.com/YiCheng0608/stock-lab/issues/316"
    assert "31 分鐘未在 Issue／PR 留言" in event["summary"]
    head = event["summary"].split("留言：", 1)[1]
    assert head.startswith("照規則我不會自己重開") and len(head) <= 120
    assert event["detail"] == doc["last_message"]
    assert event["tier"] == "batch" and "wake=0" in out and len(_sends(mon)) == sends
    _monitor(mon, at=NOW + 180)
    assert len(_engineer_events(mon)) == 1
    assert "wake=sent" in _monitor(mon, at=NOW + 120 + 900).stdout
    assert len(_sends(mon)) == sends + 1
    # patrol.sh lists it with the whole message.
    listing = _patrol_here(mon, at=NOW + 240)
    assert "engineer_waiting #316" in listing
    assert "最後一則訊息：" in listing and doc["last_message"] in listing
    # The next turn started: nothing new while it works.
    _session_state(mon, 40, state="working")
    _monitor(mon, at=NOW + 300)
    assert len(_engineer_events(mon)) == 1


@pytest.mark.parametrize(
    "fields", [{"commented": True}, {"state": "working"}, {"ended_at": "bad"}]
)
def test_a_commented_or_working_session_is_no_event(mon: Harness, fields) -> None:
    _session_state(mon, 90, **fields)
    _monitor(mon)
    assert _engineer_events(mon) == []


def test_commented_unknown_counts_as_no_comment(mon: Harness) -> None:
    """The hook could not read the transcript (commented null): waited on as no comment;
    background tasks in flight are named in the summary."""
    _session_state(mon, 45, commented=None, background_tasks=2)
    _monitor(mon)
    (event,) = _engineer_events(mon)
    assert event["kind"] == "engineer_waiting" and "背景工作 2 個" in event["summary"]


def test_a_session_ended_while_its_worktree_is_there_is_an_event(mon: Harness) -> None:
    """AC-3 evidence 2 (#595): ended, and task/316-a is still a worktree: engineer_ended,
    keyed by session and ended_at; its worktree gone, or no listing that poll: none."""
    doc = _session_state(mon, 1, state="ended", end_reason="other")
    mon.answer("orca_worktree_list", _worktrees("task/313-b"))
    _monitor(mon)
    assert _engineer_events(mon) == []
    mon.answer("orca_worktree_list", {"ok": False, "error": {"message": "down"}})
    out = _monitor(mon, at=NOW + 60).stdout
    assert "worktrees=failed" in out and _engineer_events(mon) == []
    mon.answer("orca_worktree_list", _worktrees("task/316-a", "task/313-b"))
    out = _monitor(mon, at=NOW + 120).stdout
    (event,) = _engineer_events(mon)
    assert event["id"] == f"engineer_ended:{ENG}:{doc['ended_at']}"
    assert event["kind"] == "engineer_ended" and event["ref"] == "#316"
    assert "已結束（other），worktree 還在" in event["summary"]
    assert event["tier"] == "batch"
    _monitor(mon, at=NOW + 180)
    assert len(_engineer_events(mon)) == 1


@pytest.mark.parametrize(
    "content",
    [
        {
            "session_id": ENG,
            "state": "ended",
            "branch": ["x"],
            "ended_at": "2026-10-25T11:00:00Z",
        },
        {"session_id": ["x"], "state": "stopped", "ended_at": "2026-10-25T11:00:00Z"},
        {"session_id": ENG, "state": "stopped", "ended_at": 5, "issue": "316"},
        ["not", "an", "object"],
        "{ partial",
    ],
)
def test_a_bad_state_file_is_skipped_alone(mon: Harness, content) -> None:
    """#595 review must-fix 1: a state file with a wrong type (a list for branch made
    record fail: no events, no heartbeat) is skipped alone; the same poll still records
    the PR and comment events, writes the heartbeat and logs session_skipped."""
    folder = mon.data / "logs" / "sessions"
    folder.mkdir(parents=True)
    text = content if isinstance(content, str) else json.dumps(content)
    (folder / "bad.json").write_text(text, encoding="utf-8")
    _session_state(mon, 45)  # a good one beside it still makes its event
    out = _monitor(mon).stdout
    kinds = {e["kind"] for e in _records(mon, "event")}
    assert {"pr_opened", "ci", "comment", "engineer_waiting"} <= kinds
    assert "poll_failed" not in out
    beat = json.loads((mon.data / "logs" / "monitor-heartbeat.json").read_text("utf-8"))
    assert beat["written_at"] == "2026-10-25T12:00:00Z"
    assert len(_engineer_events(mon)) == 1  # the good file's; the bad one makes none
    log = (mon.data / "logs" / "monitor.log").read_text(encoding="utf-8")
    # A file that is no JSON object is logged; a wrong field type just makes no event.
    unreadable = not isinstance(content, dict)
    skipped = re.search(r" session_skipped mode=\S+ bad\.json ", log)
    assert (skipped is not None) is unreadable


def test_a_turn_ended_on_an_api_error_wakes_at_once(mon: Harness) -> None:
    """#595 review must-fix 3: state failed (StopFailure): an engineer_failed event at
    once, with the error, keyed by session and ended_at."""
    doc = _session_state(
        mon,
        1,
        state="failed",
        error="rate_limit",
        error_details="429 Too Many Requests",
        last_message="API Error: Rate limit reached",
    )
    out = _monitor(mon).stdout
    (event,) = _engineer_events(mon)
    assert event["id"] == f"engineer_failed:{ENG}:{doc['ended_at']}"
    assert event["ref"] == "#316"
    assert (
        "回合因 API 錯誤中斷（rate_limit：429 Too Many Requests）" in event["summary"]
    )
    assert "wake=sent" in out
    _monitor(mon, at=NOW + 60)
    assert len(_engineer_events(mon)) == 1


def test_a_failure_without_details_has_no_empty_brackets(mon: Harness) -> None:
    _session_state(mon, 1, state="failed", error="overloaded", error_details="")
    _monitor(mon)
    (event,) = _engineer_events(mon)
    assert "回合因 API 錯誤中斷（overloaded）：" in event["summary"]


def test_a_bad_state_file_is_logged_once_until_it_changes(mon: Harness) -> None:
    """#595 review: session_skipped is logged once per file and mtime, not every poll."""
    folder = mon.data / "logs" / "sessions"
    folder.mkdir(parents=True)
    bad = folder / "bad.json"
    bad.write_text("{ partial", encoding="utf-8")
    log = mon.data / "logs" / "monitor.log"

    def count() -> int:
        return log.read_text(encoding="utf-8").count(" session_skipped ")

    _monitor(mon)
    _monitor(mon, at=NOW + 60)
    _monitor(mon, at=NOW + 120)
    assert count() == 1
    stat = bad.stat()
    os.utime(bad, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
    _monitor(mon, at=NOW + 180)
    assert count() == 2
    bad.unlink()
    _monitor(mon, at=NOW + 240)
    assert count() == 2


# Wake tiers (#711; decided on #711, comment 6880209185) ---------------------------------


def _eq():
    """event_queue.py itself, for the tier of each source."""
    sys.path.insert(0, str(OPS))
    try:
        import event_queue
    finally:
        sys.path.remove(str(OPS))
    return event_queue


def _src():
    """stock-lab's event source (tools/ops/stock_lab_events.py, #1460): the job logs and
    the watchdog's, moved out of event_queue.py."""
    sys.path.insert(0, str(OPS))
    try:
        import stock_lab_events
    finally:
        sys.path.remove(str(OPS))
    return stock_lab_events


def _tier(event: dict) -> str:
    return f"quiet:{event['quiet']}" if event.get("quiet") else event["tier"]


@pytest.mark.parametrize(
    ("conclusion", "merge", "expected"),
    [
        ("SUCCESS", "BLOCKED", {"pr_opened": "batch", "ci": "now"}),
        ("FAILURE", "BLOCKED", {"pr_opened": "batch", "ci": "urgent"}),
        ("SUCCESS", "DIRTY", {"ci": "now", "merge_state": "urgent"}),
        ("SUCCESS", "BEHIND", {"ci": "now", "merge_state": "now"}),
        ("SUCCESS", "CLEAN", {"ci": "now", "merge_state": "now"}),
    ],
)
def test_pr_events_tiers(conclusion: str, merge: str, expected: dict) -> None:
    """A new PR rides on the next wake (its first CI result comes ~14 minutes later); CI
    green and BEHIND wake now; CI red and DIRTY are urgent."""
    events = _eq().pr_events([_pr(conclusion=conclusion, merge=merge)], [])
    tiers = {e["kind"]: e["tier"] for e in events}
    assert {k: tiers[k] for k in expected} == expected


@pytest.mark.parametrize(
    ("number", "body", "expected"),
    [
        ("316", "提問：A 還是 B？", "urgent"),
        ("316", "\n  提問：前面的空行與空白可以", "urgent"),
        ("316", "請看一下這個", "urgent"),  # no type
        ("316", "**提問：**加粗不算類型", "urgent"),
        ("1", "回報：#1 上的留言一律是急件", "urgent"),
        ("316", "回報：PR #900 已開，CI 跑中", "batch"),
        ("316", "回報：必修已修，head abc", "batch"),
        ("316", "回報：開工\n\n- session：x", "quiet:echo"),
        ("316", "回報：收到決定，照做", "quiet:echo"),
        ("316", "決定：採 A", "now"),
        ("316", "review：可合併", "now"),
        ("316", "統籌承諾：合併後清", "now"),
        (
            "316",
            "決定：照做。\r\n\r\n<!-- stock-lab:coordinator -->",
            "quiet:coordinator_comment",
        ),
        (
            "1",
            "待使用者：請開統籌。…\n\n（事件 monitor `tools/ops/monitor.sh` 自動留言，同一心跳只留一則）",
            "quiet:monitor_comment",
        ),
    ],
)
def test_comment_tiers(number: str, body: str, expected: str) -> None:
    comment = {
        **_comment(5, "2026-10-25T12:00:00Z", body=body),
        "issue_url": f"https://api.github.com/repos/YiCheng0608/stock-lab/issues/{number}",
    }
    (event,) = _eq().comment_events([comment], 0)
    assert _tier(event) == expected


def test_the_monitors_own_1_comment_is_known_by_its_url(mon: Harness) -> None:
    """The stale line's URL marks the monitor's own comment quiet, whatever its text."""
    eq = _eq()
    url = "https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-77"
    comment = {
        **_comment(77, "2026-10-25T12:00:00Z", body="待使用者：請開統籌"),
        "issue_url": "https://api.github.com/repos/YiCheng0608/stock-lab/issues/1",
        "html_url": url,
    }
    (event,) = eq.comment_events([comment], 0, {url})
    assert event["quiet"] == "monitor_comment"
    logs = mon.data / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    eq.note_stale(logs, NOW, "heartbeat:none", url)
    assert eq.Queue(logs).stale_urls == {url}


def test_job_end_tiers(tmp_path) -> None:
    """daily: a success rides on the next wake, a failure is urgent. news: a failure after
    a success (or the first end line read) or after another kind of failure wakes now; the
    same kind of failure again, (exit not 0, news_llm_exit) alike, rides on the next wake
    (#711 決定 6880209185, review 6880734119)."""
    (tmp_path / "daily-20261025.log").write_text(
        "===== 2026-10-25T10:00:00Z end exit=0\n===== 2026-10-25T11:00:00Z end exit=1\n",
        encoding="utf-8",
    )
    (tmp_path / "news-20261024.log").write_text(
        "===== 2026-10-24T22:00:00Z end exit=0 news_llm_exit=1\n", encoding="utf-8"
    )
    (tmp_path / "news-20261025.log").write_text(
        "===== 2026-10-25T00:00:00Z end exit=0 news_llm_exit=1\n"
        "===== 2026-10-25T02:00:00Z end exit=0 news_llm_exit=0\n"
        "===== 2026-10-25T04:00:00Z end exit=0 news_llm_exit=wrapper_error\n"
        "===== 2026-10-25T06:00:00Z end exit=1 news_llm_exit=1\n"
        "===== 2026-10-25T08:00:00Z end exit=1 news_llm_exit=1\n"
        "===== 2026-10-25T12:00:00Z end exit=1 news_llm_exit=0\n",
        encoding="utf-8",
    )
    origin = datetime(2026, 10, 24, 23, tzinfo=timezone.utc).timestamp()
    tiers = {e["at"]: e["tier"] for e in _src().job_events(tmp_path, origin)}
    assert tiers == {
        "2026-10-25T10:00:00Z": "batch",
        "2026-10-25T11:00:00Z": "urgent",
        # The failure at 22:00 is before the origin, yet it makes 00:00 a repeat.
        "2026-10-25T00:00:00Z": "batch",
        "2026-10-25T04:00:00Z": "now",
        # News collection itself failed after news-llm failures: a new kind of failure.
        "2026-10-25T06:00:00Z": "now",
        "2026-10-25T08:00:00Z": "batch",
        # exit=1 again, but news-llm no longer fails: another kind.
        "2026-10-25T12:00:00Z": "now",
    }


def test_gzipped_job_logs_keep_their_events_and_tail(tmp_path) -> None:
    """AC-3 (#1440): a job log job.py gzipped after 7 days is read like the .log, its
    events keep their ids (the .log name), and the tail of a job stopped for 7 days is
    its last end line, not 沒有日誌."""
    import gzip

    eq = _src()
    text = "===== 2026-10-25T10:00:00Z end exit=1 seconds=5\n"
    (tmp_path / "daily-20261025.log").write_text(text, encoding="utf-8")
    plain = eq.job_events(tmp_path, 0)
    tails = eq.job_tails(tmp_path)
    (tmp_path / "daily-20261025.log").unlink()
    (tmp_path / "daily-20261025.log.gz").write_bytes(gzip.compress(text.encode()))
    (tmp_path / "daily-20261024.log").write_text(
        "===== 2026-10-24T10:00:00Z end exit=0 seconds=5\n", encoding="utf-8"
    )
    assert [e["id"] for e in eq.job_events(tmp_path, 0)] == [
        "job:daily-20261024.log:2026-10-24T10:00:00Z",
        *(e["id"] for e in plain),
    ]
    # The tail names the file it read.
    assert eq.job_tails(tmp_path)["daily"] == tails["daily"].replace(
        ".log ", ".log.gz ", 1
    )
    assert tails["daily"].startswith(
        "daily-20261025.log ===== 2026-10-25T10:00:00Z end"
    )


@pytest.mark.parametrize(
    "data", [b"\x1f\x8b\x08\x00garbage-that-is-no-deflate-stream", b"\x1f\x8b"]
)
def test_a_damaged_gzipped_job_log_is_skipped(tmp_path, data) -> None:
    """#1440 review: a damaged (zlib.error) or cut-short (EOFError) .log.gz is skipped
    like an unreadable .log; the monitor's poll does not fail on it."""
    eq = _src()
    (tmp_path / "daily-20261024.log.gz").write_bytes(data)
    assert eq.job_events(tmp_path, 0) == []
    assert eq.job_tails(tmp_path)["daily"].startswith("daily-20261024.log.gz ")


def test_gh_auth_is_urgent_and_slots_wake_at_once(tmp_path) -> None:
    eq = _eq()
    (event,) = eq.gh_refused_events(NOW, "HTTP 401")
    assert event["tier"] == "urgent"
    (slots,), _ = eq.slot_events(_worktrees("task/316-a"), {}, NOW)
    assert slots["tier"] == "now"  # batch before #1582


@pytest.mark.parametrize(
    ("doc", "gone", "expected"),
    [
        ({"state": "failed", "error": "rate_limit"}, None, "batch"),
        ({"state": "failed", "error": "overloaded"}, None, "urgent"),
        (
            {"state": "stopped", "commented": False},
            {"task/316-a"},
            "quiet:task_pr_gone",
        ),
        ({"state": "stopped", "commented": False}, {"task/999-z"}, "batch"),
        ({"state": "stopped", "commented": False}, None, "batch"),  # gone unknown
        ({"state": "ended"}, {"task/316-a"}, "quiet:task_pr_gone"),
        ({"state": "ended"}, set(), "batch"),
    ],
)
def test_engineer_session_tiers(doc: dict, gone, expected: str) -> None:
    """A usage limit rides on the next wake (the coordinator shares the account); other
    API errors are urgent; a waiting or ended session is quiet once its task's PR left
    the open list, batch otherwise and when that is not known."""
    doc = {
        "session_id": "s1",
        "issue": 316,
        "branch": "task/316-a",
        "ended_at": "2026-10-25T11:00:00Z",
        **doc,
    }
    event = _eq()._session_event(doc, NOW, {"task/316-a"}, gone)
    assert _tier(event) == expected


def test_gone_branches_are_kept_seven_days(mon: Harness) -> None:
    """A PR that leaves the open list leaves its head branch in the state for 7 days; a
    branch with an open PR again is taken out; a state without the map gives None, so a
    waiting session stays batch (#711 決定 6880209185 第 3 點)."""
    eq = _eq()
    pr = {"number": 900, "headRefName": "task/316-a"}
    opened, gone, known = eq.gone_branches({}, [pr], NOW)
    assert opened == {"900": "task/316-a"} and gone == {} and known is None
    state = {"pr_branches": opened, "gone_branches": gone}
    opened, gone, known = eq.gone_branches(state, [], NOW + 60)
    assert opened == {} and gone == {"task/316-a": "2026-10-25T12:01:00Z"}
    assert known == {"task/316-a"}
    state = {"pr_branches": opened, "gone_branches": gone}
    # A failed PR poll keeps the map; seven days later the branch is dropped.
    assert eq.gone_branches(state, None, NOW + 86400)[2] == {"task/316-a"}
    assert eq.gone_branches(state, [], NOW + 60 + 7 * 86400)[1] == {}
    # The same branch opens a PR again: not gone.
    assert eq.gone_branches(state, [{**pr, "number": 901}], NOW + 120)[2] == set()
    # The monitor keeps it across polls: gh pr list asks for headRefName.
    mon.answer("gh_pr_list", [{**_pr(), "headRefName": "task/316-a"}])
    _monitor(mon)
    mon.answer("gh_pr_list", [])
    _monitor(mon, at=NOW + 60)
    state = json.loads((mon.data / "logs" / "monitor-state.json").read_text("utf-8"))
    assert state["gone_branches"] == {"task/316-a": "2026-10-25T12:01:00Z"}
    assert "headRefName" in next(c for c in mon.calls("gh") if c.startswith("pr list"))
    # Its engineer's turn stopped without a comment: queued, no wake.
    _done(mon, str(len(_records(mon, "event"))))
    _session_state(mon, 31)
    out = _monitor(mon, at=NOW + 120).stdout
    (event,) = _engineer_events(mon)
    assert event["quiet"] == "task_pr_gone" and "unnotified=0 wake=0" in out


def _batch_comment(
    mon: Harness, id_: int, at: str, body: str = "回報：PR 已開"
) -> None:
    mon.answer("gh_comments", [_comment(id_, at, body=body)])


def test_a_batch_event_waits_for_the_next_wake_up_to_15_minutes(mon: Harness) -> None:
    """A 回報 alone does not wake; it goes with a now event that comes within 15 minutes,
    or wakes by itself once it has waited 15 minutes (BATCH_CAP)."""
    _monitor(mon)
    _done(mon, "3")
    sends = len(_sends(mon))
    _batch_comment(mon, 20, "2026-10-25T12:00:30Z")
    out = _monitor(mon, at=NOW + 60).stdout
    assert "pending=1 unnotified=1 wake=0" in out
    _monitor(mon, at=NOW + 60 + 840)  # 14 minutes: not yet
    assert len(_sends(mon)) == sends
    out = _monitor(mon, at=NOW + 60 + 900).stdout
    assert "wake=sent" in out and len(_sends(mon)) == sends + 1
    _monitor(mon, at=NOW + 60 + 960)
    assert len(_sends(mon)) == sends + 1
    # A now event takes the waiting batch along at once.
    _batch_comment(mon, 21, "2026-10-25T12:20:00Z")
    _monitor(mon, at=NOW + 1260)
    assert len(_sends(mon)) == sends + 1
    mon.answer("gh_comments", [_comment(22, "2026-10-25T12:22:00Z", body="review：可")])
    out = _monitor(mon, at=NOW + 1380).stdout
    assert "wake=sent" in out and _sent(mon).startswith("有 3 個事件")


def test_a_batch_event_at_its_cap_waits_for_a_failed_wake_to_be_due(
    mon: Harness,
) -> None:
    """At the cap a batch event wakes as a now one: a failed wake is tried again after
    ten minutes, not on every poll."""
    _monitor(mon)
    _done(mon, "3")
    _batch_comment(mon, 20, "2026-10-25T12:00:30Z")
    _monitor(mon, at=NOW + 60)
    mon.answer("orca_terminal_wait", _ok({"wait": {"satisfied": False}}))
    _monitor(mon, at=NOW + 960)
    assert [w["detail"] for w in _records(mon, "wake")][-1] == "not_idle"
    waits = len([c for c in mon.calls("orca") if c.startswith("terminal wait")])
    _monitor(mon, at=NOW + 1020)
    assert len([c for c in mon.calls("orca") if c.startswith("terminal wait")]) == waits
    mon.answer("orca_terminal_wait", _ok({"wait": {"satisfied": True}}))
    assert "wake=sent" in _monitor(mon, at=NOW + 960 + 600).stdout


def test_an_urgent_event_is_tried_again_on_every_poll(mon: Harness) -> None:
    """提問 while the coordinator terminal is not idle: tried again on the next poll,
    not ten minutes later, until it is sent."""
    _monitor(mon)
    _done(mon, "3")
    mon.answer("orca_terminal_wait", _ok({"wait": {"satisfied": False}}))
    mon.answer("gh_comments", [_comment(30, "2026-10-25T12:00:30Z", body="提問：A？")])
    for minute in (1, 2, 3):
        _monitor(mon, at=NOW + 60 * minute)
    assert [w["detail"] for w in _records(mon, "wake")][-3:] == ["not_idle"] * 3
    mon.answer("orca_terminal_wait", _ok({"wait": {"satisfied": True}}))
    out = _monitor(mon, at=NOW + 240).stdout
    assert "wake=sent" in out and _sent(mon).startswith("有 1 個事件")
    # Sent: not again.
    _monitor(mon, at=NOW + 300)
    assert len([w for w in _records(mon, "wake") if w["ok"]]) == 2


@pytest.mark.parametrize(
    ("body", "wakes"),
    [
        ("回報：開工\n\n- session：x", False),
        ("回報：收到決定", False),
        ("部署：tag `v1` 的 image 已啟動\n\n<!-- stock-lab:coordinator -->", False),
        ("決定：採 A", True),
    ],
)
def test_echoes_and_deploy_comments_wake_nobody(mon: Harness, body, wakes) -> None:
    _monitor(mon)
    _done(mon, "3")
    sends = len(_sends(mon))
    mon.answer("gh_comments", [_comment(40, "2026-10-25T12:00:30Z", body=body)])
    _monitor(mon, at=NOW + 60)
    _monitor(mon, at=NOW + 60 + 900)
    assert (len(_sends(mon)) > sends) is wakes


def test_patrol_labels_the_tiers_and_names_the_latest_wake(mon: Harness) -> None:
    """patrol.sh: each pending event with its tier; the header says how many ride on the
    next wake and, for those no wake covered yet, by when they wake (UTC)."""
    _monitor(mon)
    _done(mon, "3")
    _batch_comment(mon, 20, "2026-10-25T12:00:30Z")
    _monitor(mon, at=NOW + 60)
    out = _patrol_here(mon, at=NOW + 120)
    assert (
        "未處理事件：1 個（seq 4～4）；搭下一次 1 個，最晚 2026-10-25T12:16:00Z 喚醒"
        in out
    )
    assert "  搭下一次 [4] comment #316 " in out
    mon.answer("gh_comments", [_comment(22, "2026-10-25T12:02:30Z", body="提問：A？")])
    _monitor(mon, at=NOW + 180)
    out = _patrol_here(mon, at=NOW + 240)
    # Woken: the batch event is no longer waiting for its cap.
    assert "未處理事件：2 個（seq 4～5）；搭下一次 1 個\n" in out
    assert "  急件 [5] comment #316 " in out


@pytest.mark.parametrize("failed", ["not_idle", "prompt_blocked"])
def test_the_replay_counts_wakes_and_urgent_delays(tmp_path, failed: str) -> None:
    """#711 AC-3: wake_replay.py gives each stored event its tier now, replays a poll a
    minute with wake_due (busy where the real monitor saw not_idle, or since #720
    prompt_blocked: a terminal at a menu is not idle either), and lists each urgent
    event's real and replayed wake."""
    eq = _eq()

    def at(s: int) -> str:
        return eq.iso(NOW + s)

    def event(seq: int, s: int, kind: str, summary: str, id_: str) -> dict:
        return {
            "type": "event",
            "seq": seq,
            "detected_at": at(s),
            "id": id_,
            "kind": kind,
            "ref": "#316" if kind == "comment" else "PR #324",
            "summary": summary,
            "url": "",
            "at": None,
        }

    def wake(s: int, ok: bool, upto: int) -> dict:
        return {
            "type": "wake",
            "at": at(s),
            "ok": ok,
            "terminal": "t",
            "upto": upto,
            "detail": "sent" if ok else failed,
        }

    rows = [
        event(1, 0, "comment", "回報：PR 已開", "comment:1"),
        wake(0, True, 1),
        event(2, 60, "comment", "回報：開工", "comment:2"),
        wake(60, True, 2),
        event(3, 120, "ci", "CI success", f"ci:324:{'c' * 12}:1:success"),
        wake(120, True, 3),
        event(4, 3600, "comment", "提問：A？", "comment:4"),
        wake(3600, False, 3),
        wake(4200, True, 4),
    ]
    queue = tmp_path / "events.jsonl"
    queue.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
        encoding="utf-8",
    )
    out = tmp_path / "replay.md"
    result = subprocess.run(
        [sys.executable, str(OPS / "wake_replay.py"), str(queue), "--out", str(out)],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert result.returncode == 0, result.stderr
    text = out.read_text(encoding="utf-8")
    # Real 4; the old rule replayed 4; the new one 2: the 回報 rides on the CI wake,
    # the echo wakes nobody, the 提問 is tried again on the next poll.
    assert f"| {at(0)} 起 | 4 | 4 | 4 | 2 | 50.0% | 50.0% | 1 | 0 |" in text
    assert (
        f"| 4 | comment | #316 | {at(3600)} | {at(4200)} | {at(3660)} | -540 |" in text
    )
    assert "- quiet:echo：1" in text and "- batch：1" in text
    assert "| 4 | 4 | 4 | 2 |" in result.stdout


# --- an engineer terminal at a permission or trust menu (#873) -----------------------
# #864, #866 (2026-11-20): engineers at a permission menu for about 7 hours, no event.
# The monitor runs here on the host (the fake orca on PATH), so wake_listener.py
# --terminals runs the fake as a program: Linux only, as test_wake_listener's /worktrees.
needs_exec_orca = pytest.mark.skipif(
    os.name == "nt", reason="the fake orca is a bash script run as a program"
)
ENGINEER = "term_eng"
ENGINEER_BRANCH = "refs/heads/task/10-x"
MENU_COMMAND = "echo '- x' >> /tmp/m/MEMORY.md"
# As `orca terminal read --screen` gave it for Claude Code 2.1.329 at a Bash permission
# menu (2026-11-20, the AC-1 trial; only the command changed).
RULE = "╌" * 40
MENU_SCREEN = [
    " ▐▛███▛█   Claude Code v2.1.329",
    "❯ Run exactly this one command with the Bash tool and nothing else",
    "● Appending to the memory index",
    f"  ⎿  $ {MENU_COMMAND}",
    "─" * 40,
    " Bash command",
    ' Tip: auto mode handles these prompts for you — choose "switch to auto mode" below',
    " Append to the memory index",
    RULE,
    f" {MENU_COMMAND}",
    RULE,
    " This command requires approval",
    " Do you want to proceed?",
    " ❯ 1. Yes",
    "   2. Yes, and don’t ask again for: echo *",
    "   4. No",
    " Esc to cancel · Tab to amend",
]
BOXED_SCREEN = [
    f"⏺ Bash({MENU_COMMAND})",
    "╭──────────────────────────────────────────────╮",
    "│ Bash command                                 │",
    "│                                              │",
    f"│   {MENU_COMMAND}             │",
    "│   Append to the memory index                 │",
    "│                                              │",
    "│ Do you want to proceed?                      │",
    "│ ❯ 1. Yes                                     │",
    "│   2. No, and tell Claude what to do (esc)    │",
    "╰──────────────────────────────────────────────╯",
]
TRUST_SCREEN = [
    "│ Do you trust the files in this folder?       │",
    "│ ❯ 1. Yes, proceed                            │",
    "│   2. No, exit                                │",
]
NO_WAIT = object()  # Orca cannot tell: no agentWait in the show answer


def _engineer(h: Harness, wait=None, screen=MENU_SCREEN, rows=None) -> None:
    """`orca terminal list` with the engineer's Claude Code terminal and the bare shell
    Orca opens in the same worktree; `terminal show` with WAIT as its agentWait."""
    if rows is None:
        rows = [
            {
                "handle": ENGINEER,
                "branch": ENGINEER_BRANCH,
                "title": "#10 x",
                "agentIdentity": "claude",
            },
            {
                "handle": "term_shell",
                "branch": ENGINEER_BRANCH,
                "title": "MINGW64:/c/wt/task-10-x",
            },
        ]
    h.answer("orca_terminal_list", _ok({"terminals": rows}))
    shown = {"handle": ENGINEER}
    if wait is not NO_WAIT:
        shown["agentWait"] = wait
    h.answer("orca_terminal_show", _ok({"terminal": shown}))
    h.answer(
        "orca_terminal_read",
        _ok({"terminal": {"handle": ENGINEER, "status": "running", "tail": screen}}),
    )


def _menu_events(h: Harness) -> list[dict]:
    return [e for e in _records(h, "event") if e["kind"] == "engineer_prompt_blocked"]


def _polls(h: Harness, minutes) -> None:
    for minute in minutes:
        _monitor(h, at=NOW + 60 * minute)


@needs_exec_orca
def test_an_engineer_at_a_permission_menu_for_ten_minutes_is_one_now_event(
    mon: Harness,
) -> None:
    """#873 AC-1: 10 minutes at the menu is one now event (Issue, handle, since, the
    command's first line), and it wakes the coordinator; under 10 minutes nothing; the
    same stretch never again; nothing typed into the engineer terminal, the bare shell
    never read."""
    _engineer(mon, wait={"source": "hook"})
    _polls(mon, range(10))  # 12:00 … 12:09
    assert _menu_events(mon) == []
    sends = len(_sends(mon))
    _monitor(mon, at=NOW + 600)
    [event] = _menu_events(mon)
    assert event["id"] == f"engineer_prompt_blocked:{ENGINEER}:2026-10-25T12:00:00Z"
    assert event["tier"] == "now" and event["ref"] == "#10"
    assert event["url"] == "https://github.com/YiCheng0608/stock-lab/issues/10"
    assert event["summary"] == (
        f"工程師 terminal {ENGINEER} 從 2026-10-25T12:00:00Z（台北 2026-10-25 20:00）"
        f"起停在權限或信任確認框 10 分鐘：{MENU_COMMAND}"
    )
    assert len(_sends(mon)) == sends + 1
    _polls(mon, range(11, 40))
    assert len(_menu_events(mon)) == 1
    calls = mon.calls("orca")
    assert not any("term_shell" in c for c in calls)
    assert not any(c.startswith("terminal send") and ENGINEER in c for c in calls)
    assert f"terminal read --terminal={ENGINEER} --screen --limit 60 --json" in calls


@needs_exec_orca
def test_a_menu_that_went_away_starts_a_new_stretch(mon: Harness) -> None:
    """#873 AC-1: the menu gone (agentWait null), then back: timed again from then."""
    _engineer(mon, wait={"source": "hook"})
    _polls(mon, range(9))
    _engineer(mon, wait=None)
    _monitor(mon, at=NOW + 540)
    _engineer(mon, wait={"source": "title"})
    _polls(mon, range(10, 20))  # 12:10 … 12:19: under 10 minutes of the new stretch
    assert _menu_events(mon) == []
    _monitor(mon, at=NOW + 1200)
    assert [e["id"] for e in _menu_events(mon)] == [
        f"engineer_prompt_blocked:{ENGINEER}:2026-10-25T12:10:00Z"
    ]


@needs_exec_orca
def test_a_trust_menu_counts_and_orca_that_cannot_tell_keeps_the_stretch(
    mon: Harness,
) -> None:
    """#873 AC-1: a trust menu is a menu too (its question in place of a command); a
    poll where Orca cannot tell (no agentWait) or the list fails neither ends nor starts
    the stretch."""
    trust = {"source": "prompt-text", "reason": "trust"}
    _engineer(mon, wait=trust, screen=TRUST_SCREEN)
    _polls(mon, range(3))
    _engineer(mon, wait=NO_WAIT)
    _polls(mon, range(3, 6))
    mon.answer("orca_terminal_list", {"ok": False, "error": {"code": "x"}})
    assert "terminals=failed" in _monitor(mon, at=NOW + 360).stdout
    _engineer(mon, wait=trust, screen=TRUST_SCREEN)
    _polls(mon, range(7, 11))
    [event] = _menu_events(mon)
    assert event["id"].endswith(":2026-10-25T12:00:00Z")
    assert event["summary"].endswith("：Do you trust the files in this folder?")


@needs_exec_orca
def test_the_coordinator_at_a_menu_stays_on_the_720_path(mon: Harness) -> None:
    """#873 AC-1: the coordinator's own terminal (master, or the heartbeat's handle on a
    task branch) is never an engineer event: its wakes are prompt_blocked as before."""
    _at_menu(mon)
    _engineer(
        mon,
        wait={"source": "hook"},
        rows=[
            {
                "handle": "term_coord",
                "branch": "refs/heads/master",
                "agentIdentity": "claude",
            },
            {
                "handle": "term_coord",
                "branch": "refs/heads/task/316-a",
                "agentIdentity": "claude",
            },
            {"handle": "term_shell", "branch": ENGINEER_BRANCH},
        ],
    )
    _polls(mon, range(12))
    assert _menu_events(mon) == []
    assert {w["detail"] for w in _records(mon, "wake")} == {"prompt_blocked"}
    state = json.loads(
        (mon.data / "logs" / "monitor-state.json").read_text(encoding="utf-8")
    )
    assert state["engineer_menus"] == {}


@needs_exec_orca
def test_patrol_shows_the_engineer_menu_in_the_events_and_the_slots(
    mon: Harness,
) -> None:
    """#873 AC-1: the event line (立即) and the slot lines both name it."""
    from test_coordinator_scripts import _slot_answer

    root = mon.root.as_posix()
    mon.write(
        "git_worktrees.txt",
        f"worktree {root}/repo\nHEAD {'0' * 40}\nbranch refs/heads/master\n\n"
        f"worktree {root}/wt\nHEAD {'a' * 40}\nbranch {ENGINEER_BRANCH}\n",
    )
    mon.answer("gh_questions", _slot_answer())
    _engineer(mon, wait={"source": "hook"})
    _polls(mon, range(11))
    result = mon.run(
        "patrol.sh",
        "--session-id",
        "coord",
        "--terminal",
        "term_coord",
        PATROL_NOW=str(NOW + 660),
    )
    out = result.stdout
    assert result.returncode == 11, out + result.stderr  # the free slots: #33
    lines = out.splitlines()
    assert any(
        line.startswith("  立即 [")
        and f"engineer_prompt_blocked #10 2026-10-25T12:00:00Z 工程師 terminal {ENGINEER}"
        in line
        for line in lines
    ), out
    assert "名額：已用 1／3（算：#10 開發中［工程師停在確認框］）" in lines, out
    assert (
        "  #10 算：開發中（沒有 PR）（task/10-x）；工程師停在確認框 11 分鐘"
        f"（terminal {ENGINEER}，2026-10-25T12:00:00Z 起，monitor 2026-10-25T12:10:00Z"
        f" 讀到）：{MENU_COMMAND}"
    ) in lines, out


def _listener_module():
    sys.path.insert(0, str(OPS))
    try:
        import wake_listener
    finally:
        sys.path.remove(str(OPS))
    return wake_listener


POWERSHELL_SCREEN = [
    " PowerShell command",
    "",
    "   Add-Content -Path x -Value y",
    "   append",
    "",
    " Do you want to proceed?",
    " ❯ 1. Yes",
]


@pytest.mark.parametrize(
    ("screen", "expected"),
    [
        (MENU_SCREEN, MENU_COMMAND),
        (BOXED_SCREEN, MENU_COMMAND),
        (TRUST_SCREEN, "Do you trust the files in this folder?"),
        (POWERSHELL_SCREEN, "Add-Content -Path x -Value y"),
        (["$ ls", "a b"], ""),
    ],
)
def test_the_menu_command_is_read_off_the_screen(screen, expected) -> None:
    assert _listener_module().menu_command(screen) == expected


def test_engineer_menus_without_a_listing_stay_as_they_were() -> None:
    eq = _eq()
    before = {
        ENGINEER: {
            "since": "2026-10-25T12:00:00Z",
            "branch": ENGINEER_BRANCH,
            "issue": 10,
            "command": "x",
        }
    }
    for answer in (None, {"ok": False}, {"ok": True, "result": {}}):
        found = eq.engineer_menu_events(before, answer, NOW + 900, "term_coord")
        assert found == ([], None)


# --- the host runner beside the container (#1509) ------------------------------------
# A resident monitor (monitor_runner.sh runs it under launchd, --runner launchd) and the
# container's --once of another host name share the queue and its lock (#338). Real
# clock here: the lock judges the resident monitor's beat by the time now.
needs_posix = pytest.mark.skipif(os.name == "nt", reason="a macOS host runner")


def _resident(h: Harness, *args: str, **env: str) -> subprocess.Popen:
    """monitor.sh without --once, as the launchd agent runs it, on host "mac"."""
    environment = {
        **{
            k: v
            for k, v in os.environ.items()
            if not k.startswith(
                ("STOCK_", "ORCA_", "CLAUDE_CODE_", "CLAUDE_CONFIG_DIR")
            )
        },
        "PATH": str(h.bin) + os.pathsep + os.environ.get("PATH", ""),
        "FAKE_DIR": h.fake.as_posix(),
        "HOME": h.home.as_posix(),
        "TMPDIR": h.temp.as_posix(),
        "STOCK_DATA_DIR": h.data.as_posix(),
        "STOCK_PYTHON": sys.executable,
        "HOSTNAME": "mac",
        **env,
    }
    return subprocess.Popen(
        [BASH, (h.ops / "monitor.sh").as_posix(), "--runner", "launchd", *args],
        env=environment,
        cwd=h.root,
        # Not a pipe: the sleep a TERM leaves behind would hold it open.
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _wait_for(check, seconds: float = 30) -> None:
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return
        time.sleep(0.1)
    raise AssertionError("timed out")


def _log_lines(h: Harness, word: str) -> list[str]:
    path = h.data / "logs" / "monitor.log"
    text = path.read_text("utf-8") if path.exists() else ""
    return [x for x in text.splitlines() if len(x.split()) > 1 and x.split()[1] == word]


def _stop(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


@needs_posix
def test_the_container_gives_way_to_the_resident_host_monitor(mon: Harness) -> None:
    """AC-2: while the host's resident monitor holds the lock, the container's --once (its
    own host name) logs already_running: no gh call, no queue line. TERM removes the
    lock, and the next --once takes over at once."""
    logs = mon.data / "logs"
    proc = _resident(mon, MONITOR_SLEEP="600")
    try:
        _wait_for(lambda: len(_log_lines(mon, "poll")) == 1)
        beat = json.loads((logs / "monitor-heartbeat.json").read_text("utf-8"))
        assert (beat["runner"], beat["host"]) == ("launchd", "mac")
        assert _log_lines(mon, "poll")[0].endswith(" runner=launchd host=mac")
        assert (logs / "monitor.lock").is_dir()
        gh, queue = len(mon.calls("gh")), (logs / "events.jsonl").read_bytes()

        result = mon.run("monitor.sh", "--once", HOSTNAME="0123456789ab")
        assert result.returncode == 0, result.stderr
        assert "monitor 已在 mac 執行" in result.stdout
        assert _log_lines(mon, "already_running")[-1].endswith(" host=mac")
        assert len(mon.calls("gh")) == gh
        assert (logs / "events.jsonl").read_bytes() == queue

        # patrol prints who polled.
        out = mon.run(
            "patrol.sh", "--session-id", "coord", "--terminal", "term_coord"
        ).stdout
        assert "，launchd @ mac）" in out
        gh = len(mon.calls("gh"))  # patrol's own GraphQL call
    finally:
        _stop(proc)
    assert proc.returncode == 143
    assert not (logs / "monitor.lock").exists()

    result = mon.run("monitor.sh", "--once", HOSTNAME="0123456789ab")
    assert result.returncode == 0, result.stderr
    assert len(mon.calls("gh")) == gh + 2
    assert _log_lines(mon, "poll")[-1].endswith(" host=0123456789ab")
    beat = json.loads((logs / "monitor-heartbeat.json").read_text("utf-8"))
    assert "runner" not in beat and "host" not in beat


def _beat_at(h: Harness, age: int) -> None:
    at = datetime.fromtimestamp(int(time.time()) - age, tz=timezone.utc)
    (h.data / "logs" / "monitor-heartbeat.json").write_text(
        json.dumps({"written_at": f"{at:%Y-%m-%dT%H:%M:%SZ}"}), "utf-8"
    )


def test_a_lock_of_another_host_holds_while_its_monitor_is_alive(mon: Harness) -> None:
    """#1509 review: the heartbeat ages with a slow poll, so a lock of another host also
    holds while its alive (written at every lock check and before every call) is
    younger than the longest step (2 x 120 + 30 s, plus a minute); both old, it is
    taken over."""
    lock = mon.data / "logs" / "monitor.lock"
    lock.mkdir()
    (lock / "pid").write_text("1 123 mac\n", encoding="utf-8", newline="\n")
    _beat_at(mon, 600)
    (lock / "alive").write_text(f"{int(time.time()) - 320}\n", encoding="utf-8")
    result = mon.run("monitor.sh", "--once", HOSTNAME="0123456789ab")
    assert "monitor 已在 mac 執行（pid 1）" in result.stdout
    assert mon.calls("gh") == []
    (lock / "alive").write_text(f"{int(time.time()) - 340}\n", encoding="utf-8")
    result = mon.run("monitor.sh", "--once", HOSTNAME="0123456789ab")
    assert result.returncode == 0 and len(mon.calls("gh")) == 2
    removed = _log_lines(mon, "lock_stale_removed")
    assert len(removed) == 1 and " host=mac beat_age_s=" in removed[0]
    assert removed[0].split("alive_age_s=")[1] in {"340", "341", "342"}


@needs_posix
def test_a_slow_poll_of_the_resident_monitor_keeps_its_lock(mon: Harness) -> None:
    """#1509 review: the host monitor's gh call hangs; its heartbeat is long past 3
    minutes, but the alive it wrote before the call holds the lock: the container's
    --once logs already_running and calls no gh."""
    logs = mon.data / "logs"
    mon.write("gh_pr_list.sleep", "20")
    proc = _resident(mon, MONITOR_SLEEP="600")
    try:
        _wait_for(
            lambda: len(mon.calls("gh")) == 1
            and (logs / "monitor.lock" / "alive").exists()
        )
        alive = int((logs / "monitor.lock" / "alive").read_text("utf-8"))
        assert abs(alive - time.time()) < 15
        _beat_at(mon, 600)  # as old as a slow poll leaves it
        result = mon.run("monitor.sh", "--once", HOSTNAME="0123456789ab")
        assert "monitor 已在 mac 執行" in result.stdout, result.stdout
        assert len(mon.calls("gh")) == 1
        assert _log_lines(mon, "lock_stale_removed") == []
        # The fake gh alone takes 20 s; a busy machine needs the rest (#1829).
        _wait_for(lambda: len(_log_lines(mon, "poll")) == 1, seconds=90)
        assert _log_lines(mon, "lock_lost") == []
    finally:
        _stop(proc)
    assert proc.returncode == 143


def _shell_function(text: str, name: str) -> str:
    """The body of a function of monitor.sh, without its background subshells."""
    start = text.index(f"\n{name}() {{")
    line = text[start + 1 : text.index("\n", start + 1)]
    if line.endswith("}"):
        return line
    body = text[start : text.index("\n}", start)]
    return re.sub(r"\n  \(\n.*?\n  \) &(?=\n)", "", body, flags=re.S)


def test_the_main_shell_of_the_monitor_expands_no_substitution() -> None:
    """#1829: bash 5.2 loses a TERM that is pending when it expands a $(...), so past its
    traps the monitor's main shell has none: the loop, and the functions it runs itself."""
    text = (OPS / "monitor.sh").read_text("utf-8")
    loop = text[text.index("\ntrap on_term INT TERM\n") :]
    loop = loop[loop.index("\nstop_file=") :]
    assert "\n  step poll_step\n" in loop  # not poll, which expands many
    parts = {"loop": loop}
    for name in (
        *("owns_lock", "end_by_term", "on_term", "step"),
        *("disk_tick", "health_tick", "tabs_tick"),
    ):
        parts[name] = _shell_function(text, name)
    for name, part in parts.items():
        code = re.sub(r"(^|\s)#.*", "", part)
        assert not re.search(r"\$\((?!\()|`|[<>]\(", code), name


@needs_posix
def test_a_term_before_a_substitution_is_expanded_ends_the_monitor(
    mon: Harness,
) -> None:
    """#1829: bash 5.2 runs a pending trap as it starts to parse a $(...) it expands, with
    ")" already set as the end of the input, so the trap's text is a syntax error: the
    monitor ended with 1, or went on with its lock. Here the first $(...) of a line sends
    the TERM and the second is the one expanded next, in log_calls, where the TERM of a
    test that waits for the poll line lands. bash 5.3 has no such fault: this fails on 5.2
    only (CI, the containers)."""
    path = mon.ops / "monitor.sh"
    text = path.read_text("utf-8")
    head = "log_calls() { # log_calls POLL_START_MS: the calls line of this poll\n"
    assert text.count(head) == 1
    line = '  : "$(kill -TERM $$)$(echo 1)"\n'
    path.write_text(text.replace(head, head + line), "utf-8", newline="\n")
    proc = _resident(mon, MONITOR_SLEEP="600")
    try:
        assert proc.wait(timeout=30) == 143
    finally:
        _stop(proc)
    assert len(_log_lines(mon, "poll")) == 1
    assert not (mon.data / "logs" / "monitor.lock").exists()


@needs_posix
def test_a_term_while_the_listings_hang_ends_the_monitor(mon: Harness) -> None:
    """#1829 review: a TERM while the poll waits for a slow Orca listing ends the monitor
    in seconds, before launchd's KILL at 20 would leave the lock; nothing is queued."""
    logs = mon.data / "logs"
    mon.write("orca_worktree_list.hook", "sleep 40\n")
    proc = _resident(mon, MONITOR_SLEEP="600")
    try:
        _wait_for(lambda: len(mon.calls("gh")) == 2)
        time.sleep(1)  # past gh, in the wait
        assert proc.poll() is None
        proc.terminate()
        assert proc.wait(timeout=15) == 143
    finally:
        _stop(proc)
    assert not (logs / "monitor.lock").exists()
    assert not (logs / "events.jsonl").exists()


@needs_posix
def test_a_step_ends_when_its_monitor_was_killed(mon: Harness) -> None:
    """#1829 review: KILL runs no trap, so the poll's subshell is left alone: it ends after
    the call it is in, with no other gh call and nothing queued."""
    logs = mon.data / "logs"
    mon.write("gh_pr_list.sleep", "3")
    proc = _resident(mon, MONITOR_SLEEP="600")
    try:
        _wait_for(lambda: len(mon.calls("gh")) == 1)
    finally:
        proc.kill()
        proc.wait()
    time.sleep(8)  # the call's end, and time for the calls that must not come
    assert len(mon.calls("gh")) == 1
    assert not (logs / "events.jsonl").exists()


@needs_posix
def test_a_term_during_a_call_ends_the_poll_after_that_call(mon: Harness) -> None:
    """#1829: a TERM while gh runs: the monitor keeps its lock until the call has ended,
    makes no other call, writes nothing to the queue and ends with 143."""
    logs = mon.data / "logs"
    mon.write("gh_pr_list.sleep", "10")
    proc = _resident(mon, MONITOR_SLEEP="600")
    try:
        _wait_for(lambda: len(mon.calls("gh")) == 1)
        proc.terminate()
        time.sleep(1)
        assert proc.poll() is None and (logs / "monitor.lock").is_dir()
        assert proc.wait(timeout=30) == 143
    finally:
        _stop(proc)
    assert len(mon.calls("gh")) == 1
    assert not (logs / "monitor.lock").exists()
    assert not (logs / "events.jsonl").exists()
    # The fixture's heartbeat is the coordinator's: the poll wrote none of its own.
    assert not (logs / "monitor-heartbeat.json").exists()


@needs_posix
def test_the_resident_monitor_waits_for_a_held_lock(mon: Harness) -> None:
    """#1509 review: started while the container's --once holds the lock, the resident
    monitor does not end (launchd would restart it on the same minute as the next
    --once): it logs already_running once, tries again every MONITOR_LOCK_RETRY seconds
    and polls as soon as the lock is free."""
    lock = mon.data / "logs" / "monitor.lock"
    lock.mkdir()
    (lock / "pid").write_text("7 123 0123456789ab\n", encoding="utf-8", newline="\n")
    _beat_at(mon, 10)
    proc = _resident(mon, MONITOR_SLEEP="600", MONITOR_LOCK_RETRY="1")
    try:
        _wait_for(lambda: len(_log_lines(mon, "already_running")) == 1)
        time.sleep(3.5)
        assert proc.poll() is None
        held = _log_lines(mon, "already_running")
        assert len(held) == 1 and held[0].endswith(" pid=7 host=0123456789ab")
        assert mon.calls("gh") == [] and _log_lines(mon, "poll") == []
        shutil.rmtree(lock)  # the --once ended
        _wait_for(lambda: len(_log_lines(mon, "poll")) == 1)
        assert _log_lines(mon, "poll")[0].endswith(" runner=launchd host=mac")
        assert (lock / "pid").read_text("utf-8").endswith(" mac\n")
    finally:
        _stop(proc)
    assert proc.returncode == 143
    assert not lock.exists()


@needs_posix
@pytest.mark.parametrize(
    "change", ["event_queue.py", "stock_lab_events.py", "workflow.json", "new.py"]
)
def test_the_resident_monitor_ends_when_its_files_change(
    mon: Harness, change: str
) -> None:
    """AC-2: a file the monitor runs changed on disk (a deploy): before its next poll it
    logs code_changed with the file and ends; started again, it runs the new version."""
    proc = _resident(mon, MONITOR_SLEEP="1")
    try:
        _wait_for(lambda: len(_log_lines(mon, "poll")) >= 1)
        path = mon.ops / change
        with path.open("a", encoding="utf-8") as f:
            f.write("\n" if change == "workflow.json" else "\n# changed\n")
        proc.wait(timeout=30)
    finally:
        _stop(proc)
    assert proc.returncode == 0
    polls = len(_log_lines(mon, "poll"))
    changed = _log_lines(mon, "code_changed")
    assert len(changed) == 1 and changed[0].endswith(f" files={change}"), changed
    assert not (mon.data / "logs" / "monitor.lock").exists()
    # The new version: a marker the changed event_queue.py prints when it beats.
    (mon.ops / "event_queue.py").write_text(
        (mon.ops / "event_queue.py")
        .read_text("utf-8")
        .replace(
            "    _write_json(logs / BEAT, value)",
            '    value["version"] = "new"\n    _write_json(logs / BEAT, value)',
        ),
        encoding="utf-8",
    )
    proc = _resident(mon, MONITOR_SLEEP="600")
    try:
        _wait_for(lambda: len(_log_lines(mon, "poll")) == polls + 1)
    finally:
        _stop(proc)
    beat = json.loads((mon.data / "logs" / "monitor-heartbeat.json").read_text("utf-8"))
    assert beat["version"] == "new"


@pytest.mark.parametrize(
    ("args", "option"),
    [
        (["--job-logs", "x"], "--job-logs"),
        (["--prs"], "--prs 缺值"),
        (["--source-logs", "x", "--terminals"], "--terminals 缺值"),
        (["--worktrees", "w.json", "--bogus", "1"], "--bogus"),
        (["extra"], "extra"),
    ],
)
def test_record_refuses_an_option_it_does_not_know(
    mon: Harness, args: list, option: str
) -> None:
    """AC-4 (#1432 決定 7589354009): exit 64 with the option on stderr, and nothing
    written: the queue, the state and the heartbeat stay as they were."""
    _monitor(mon)
    logs = mon.data / "logs"
    files = ("events.jsonl", "monitor-state.json", "monitor-heartbeat.json")
    before = {name: (logs / name).read_bytes() for name in files}
    result = subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            str(mon.ops / "event_queue.py"),
            "record",
            str(logs),
            str(NOW + 60),
            *args,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
    )
    assert result.returncode == 64
    assert option in result.stderr and result.stdout == ""
    assert {name: (logs / name).read_bytes() for name in files} == before


def test_stale_refuses_an_option_it_does_not_know(mon: Harness) -> None:
    logs = mon.data / "logs"
    run = [sys.executable, "-X", "utf8", str(mon.ops / "event_queue.py"), "stale"]
    result = subprocess.run(
        [*run, str(logs), str(NOW), "--record"], capture_output=True, text=True
    )
    assert result.returncode == 64 and "--record" in result.stderr
    result = subprocess.run(
        [*run, str(logs), str(NOW), "--record-only"], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr


def test_a_monitor_of_another_version_is_a_failed_poll(mon: Harness) -> None:
    """AC-4: monitor.sh passing an option event_queue.py does not know (an older one's
    --job-logs) logs poll_failed and writes no heartbeat; the watchdog then reports the
    stopped monitor after 10 minutes."""
    path = mon.ops / "monitor.sh"
    text = path.read_text(encoding="utf-8")
    old = 'args+=(--source-logs "$source_logs")'
    assert text.count(old) == 1
    path.write_text(
        text.replace(old, 'args+=(--job-logs "$source_logs")'),
        encoding="utf-8",
        newline="\n",
    )
    result = mon.run("monitor.sh", "--once", MONITOR_NOW=str(NOW))
    assert result.returncode == 0, result.stderr
    assert "--job-logs" in result.stderr
    logs = mon.data / "logs"
    assert len(_log_lines(mon, "poll_failed")) == 1
    assert not (logs / "monitor-heartbeat.json").exists()
    assert not (logs / "events.jsonl").exists()


# --- #1582: the slots event's key and the reminder from patrol's verdict ---------------

# NOW is 2026-10-25 20:00 台北; 21:30～23:30 is the daily window.
HOUR = 3600


def _slot_events(h: Harness) -> list[dict]:
    return [e for e in _records(h, "event") if e["kind"] in ("slots", "slots_reminder")]


def _verdict(h: Harness, at: int, slots_exit=13, exit_code=None, **fields) -> None:
    doc = {
        "at": datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "exit": slots_exit if exit_code is None else exit_code,
        "slots_exit": slots_exit,
        "free": 2,
        "research_open": 0,
        "dispatchable": [],
        **fields,
    }
    (h.data / "logs" / "slots-verdict.json").write_text(json.dumps(doc), "utf-8")


def test_a_set_seen_before_is_a_new_slots_event(mon: Harness) -> None:
    """#1582: 2026-12-13 the set left after a close had been seen 8 hours earlier, and
    its event was dropped as a duplicate. The key now has when the set was first seen."""
    mon.answer("orca_worktree_list", _worktrees("task/1477-a", "task/1509-b"))
    _monitor(mon)
    mon.answer(
        "orca_worktree_list", _worktrees("task/1477-a", "task/1509-b", "task/1578-c")
    )
    _monitor(mon, at=NOW + 60)
    mon.answer("orca_worktree_list", _worktrees("task/1477-a", "task/1509-b"))
    _monitor(mon, at=NOW + 120)
    _monitor(mon, at=NOW + 180)  # the same set again: no new event
    events = _slot_events(mon)
    assert [e["kind"] for e in events] == ["slots", "slots"]
    assert events[0]["id"] != events[1]["id"]
    assert events[1]["id"].endswith(":2026-10-25T12:02:00Z")
    assert all(e["tier"] == "now" for e in events)
    assert len(_sends(mon)) == 2  # each woke the coordinator at once


def _switched(branch: str | None) -> dict:
    """An Orca listing of the management checkout and task-316-a on BRANCH."""
    rows = [
        {"path": "C:/repo", "branch": "refs/heads/master"},
        {
            "path": "C:/wt/task-316-a",
            "branch": f"refs/heads/{branch}" if branch else "",
        },
    ]
    return _ok({"worktrees": rows})


@pytest.mark.parametrize("branch", ["local/316-with-0086", None])
def test_a_worktree_switched_to_another_branch_stays_in_the_set(branch) -> None:
    """#1799: the count holds it, the set's key does not change (no second slots event),
    and the event names the branch it is on now."""
    eq = _eq()
    (_,), before = eq.slot_events(_switched("task/316-a"), {}, NOW)
    assert eq.task_worktree_count(_switched(branch)) == 1
    (event,), after = eq.slot_events(_switched(branch), before, NOW + 60)
    assert after == before
    now_on = branch or "detached HEAD"
    assert event["summary"] == (
        f"task worktree 1 個（上限 {eq.SLOTS}）：task/316-a（在別的分支 {now_on}）"
    )


@pytest.mark.parametrize("recorded", ["task/316-a", "local/316-with-0086"])
def test_a_session_ended_on_another_branch_is_an_event(mon: Harness, recorded) -> None:
    """#1799: the state file has the task's branch or the one switched to."""
    _session_state(mon, 1, state="ended", end_reason="other", branch=recorded)
    mon.answer("orca_worktree_list", _switched("local/316-with-0086"))
    _monitor(mon)
    (event,) = _engineer_events(mon)
    assert event["kind"] == "engineer_ended" and event["ref"] == "#316"


def test_an_engineer_menu_on_another_branch_is_the_tasks() -> None:
    """#1799: the terminal's worktreePath names the Issue; one of no task is left out."""
    row = {"handle": ENGINEER, "agentWait": {"source": "hook"}, "command": "ls"}
    rows = [
        {**row, "branch": "refs/heads/local/x", "worktreePath": "C:/wt/task-10-x"},
        {**row, "handle": "term_docs", "branch": "refs/heads/docs/x"},
    ]
    answer = {"ok": True, "result": {"terminals": rows}}
    _, menus = _eq().engineer_menu_events({}, answer, NOW, "term_coord")
    assert {h: m["issue"] for h, m in menus.items()} == {ENGINEER: 10}


# --- another project's worktrees and terminals in Orca's lists (#1948) --------------------
WORKFLOW_WT = "/x/workflow/task-316-dev"


def test_another_projects_worktree_is_no_slot(mon: Harness) -> None:
    """#1948 AC-3: Orca lists every project's worktrees. One of another repo named
    task/<n>-* changes neither the number nor the set (no new event), and a session of
    ours that ended is not taken for one whose worktree is still there."""
    ours = (REPO_ID, "/x/wt/task-313-b", "task/313-b")
    _session_state(mon, 1, state="ended", end_reason="other")  # task/316-a
    mon.orca_worktrees(ours)
    _monitor(mon)
    (event,) = _slot_events(mon)
    assert event["summary"].startswith("task worktree 1 個（上限 3）：task/313-b")
    mon.orca_worktrees(ours, ("repo-other", WORKFLOW_WT, "task/316-a"))
    _monitor(mon, at=NOW + 60)
    assert _slot_events(mon) == [event]
    assert _engineer_events(mon) == []


def test_slots_are_not_judged_when_the_repo_cannot_be_told(mon: Harness) -> None:
    """#1948: no id of this project: the listing counts as not read, never as no slot used."""
    mon.orca_worktrees()
    mon.answer("orca_repo_list", _ok({"repos": []}))
    out = _monitor(mon).stdout
    assert "worktrees=failed(exit 1: orca repo list 沒有 github.com/" in out, out
    mon.answer("orca_repo_list", {"ok": False, "error": {"code": "x"}})
    assert "worktrees=failed(exit 1" in _monitor(mon, at=NOW + 60).stdout
    assert _slot_events(mon) == []


def test_a_row_that_names_no_repo_still_counts() -> None:
    """#1948: own_listing leaves out only the rows that name another repo."""
    rows = [
        {"path": "/x/task-1-a", "branch": "refs/heads/task/1-a"},
        {"path": "/x/task-2-b", "branch": "", "repoId": "mine"},
        {"path": "/x/task-3-c", "branch": "", "repoId": "theirs"},
        {"path": "/x/task-4-d", "branch": "", "id": "theirs::/x/task-4-d"},
        {"path": "/x/task-5-e", "branch": "", "id": "mine::/x/task-5-e"},
    ]
    eq = _eq()
    listing = eq.own_listing(_ok({"worktrees": rows}), "mine")
    assert eq.task_worktree_count(listing) == 3
    assert eq.own_listing(None, "mine") is None


@needs_exec_orca
def test_another_projects_engineer_at_a_menu_is_no_event(mon: Harness) -> None:
    """#1948 AC-3: the engineer terminal of another repo's task-316-* worktree makes no
    event and is not looked into; ours beside it does."""
    row = {"agentIdentity": "claude", "title": "x"}
    rows = [
        {
            **row,
            "handle": "term_theirs",
            "worktreeId": f"repo-other::{WORKFLOW_WT}",
            "worktreePath": WORKFLOW_WT,
            "branch": "refs/heads/task/316-dev",
        },
        {
            **row,
            "handle": ENGINEER,
            "worktreeId": f"{REPO_ID}::/x/wt/task-10-x",
            "worktreePath": "/x/wt/task-10-x",
            "branch": ENGINEER_BRANCH,
        },
    ]
    _engineer(mon, wait={"source": "hook"}, rows=rows)
    _polls(mon, range(11))
    assert [e["ref"] for e in _menu_events(mon)] == ["#10"]
    assert not any("term_theirs" in c for c in mon.calls("orca"))
    # Whose they are cannot be told: every one counts, so ours is never missed.
    mon.answer("orca_repo_list", _ok({"repos": []}))
    assert "terminals=failed" not in _monitor(mon, at=NOW + 660).stdout
    _monitor(mon, at=NOW + 1260)
    assert sorted(e["ref"] for e in _menu_events(mon)) == ["#10", "#316"]


def test_a_set_found_in_the_daily_window_is_recorded_after_it(mon: Harness) -> None:
    mon.answer("orca_worktree_list", _worktrees("task/316-a"))
    in_window = NOW + 2 * HOUR  # 22:00 台北
    _monitor(mon, at=in_window)
    assert _slot_events(mon) == []
    _monitor(mon, at=NOW + 3 * HOUR + 30 * 60)  # 23:30
    (event,) = _slot_events(mon)
    assert event["id"].endswith(":2026-10-25T14:00:00Z")


def test_a_verdict_of_13_reminds_once_an_hour(mon: Harness) -> None:
    _monitor(mon)
    _verdict(mon, NOW + 30)
    _monitor(mon, at=NOW + 60)
    _monitor(mon, at=NOW + 120)
    (event,) = _slot_events(mon)
    assert event["kind"] == "slots_reminder" and event["tier"] == "now"
    assert event["id"] == "slots_reminder:13:2026-10-25T20"
    assert event["summary"] == "名額空 2 個、研究單 0 張（patrol 20:00 判定 exit 13）"
    _monitor(mon, at=NOW + HOUR)
    assert [e["id"] for e in _slot_events(mon)][-1] == "slots_reminder:13:2026-10-25T21"


def test_a_verdict_of_11_names_the_tasks(mon: Harness) -> None:
    _monitor(mon)
    _verdict(mon, NOW + 30, slots_exit=11, research_open=2, dispatchable=[33, 34])
    _monitor(mon, at=NOW + 60)
    (event,) = _slot_events(mon)
    assert (
        event["summary"]
        == "名額空 2 個、研究單 2 張、可派 #33、#34（patrol 20:00 判定 exit 11）"
    )


@pytest.mark.parametrize(
    ("slots_exit", "exit_code", "marker"),
    [(0, 0, False), (13, 10, False), (11, 10, False), (None, 0, False), (13, 0, True)],
)
def test_a_verdict_that_is_not_11_or_13_reminds_of_nothing(
    mon: Harness, slots_exit, exit_code, marker
) -> None:
    """0 stops the reminders; the handoff's 10 and a handoff marker's run are not 11／13."""
    _monitor(mon)
    _verdict(mon, NOW + 30, slots_exit=slots_exit, exit_code=exit_code, marker=marker)
    _monitor(mon, at=NOW + 60)
    assert _slot_events(mon) == []


def test_exit_12_with_research_below_the_limit_still_reminds(mon: Harness) -> None:
    _monitor(mon)
    _verdict(mon, NOW + 30, slots_exit=13, exit_code=12)
    _monitor(mon, at=NOW + 60)
    assert [e["kind"] for e in _slot_events(mon)] == ["slots_reminder"]


def test_a_verdict_older_than_a_day_is_stale(mon: Harness) -> None:
    _verdict(mon, NOW - 86400 - 1)
    out = _monitor(mon).stdout
    assert _slot_events(mon) == []
    assert "slots_verdict=stale" in out
    log = (mon.data / "logs" / "monitor.log").read_text(encoding="utf-8")
    assert "slots_verdict=stale" in log.splitlines()[-2]  # the poll, then calls


@pytest.mark.parametrize(
    "text", ['{"at": "2026-10-25T12:00:30Z", "exit": 13, "slots_ex', "", "[]", "{}"]
)
def test_a_half_written_verdict_is_no_verdict(mon: Harness, text: str) -> None:
    _monitor(mon)
    (mon.data / "logs" / "slots-verdict.json").write_text(text, "utf-8")
    out = _monitor(mon, at=NOW + 60).stdout
    assert _slot_events(mon) == []
    assert "stale" not in out


def test_the_daily_window_reminds_of_nothing_and_23_oclock_after_it(
    mon: Harness,
) -> None:
    _monitor(mon)
    _verdict(mon, NOW + 30)
    _monitor(mon, at=NOW + 2 * HOUR)  # 22:00
    assert _slot_events(mon) == []
    _monitor(mon, at=NOW + 3 * HOUR + 30 * 60)  # 23:30
    (event,) = _slot_events(mon)
    assert event["id"] == "slots_reminder:13:2026-10-25T23"


def test_a_verdict_before_the_set_changed_reminds_only_with_a_slot_free(
    mon: Harness,
) -> None:
    """Judged before the task worktrees changed: with 3 now (patrol has not seen this
    set) nothing; with fewer than 3 the reminder goes on."""
    _verdict(mon, NOW - 60)
    _monitor(mon)  # 3 worktrees, first seen now: the verdict is older
    assert _slot_events(mon) == []
    mon.answer("orca_worktree_list", _worktrees("task/316-a", "task/313-b"))
    _monitor(mon, at=NOW + 60)
    assert {e["kind"] for e in _slot_events(mon)} == {"slots", "slots_reminder"}


def test_the_replay_gives_the_slots_events_their_tier() -> None:
    sys.path.insert(0, str(OPS))
    try:
        import wake_replay
    finally:
        sys.path.remove(str(OPS))
    events = [
        {
            "seq": 1,
            "id": "slots:7ac8f49279",
            "kind": "slots",
            "ref": "並行名額",
            "summary": "task worktree 2 個（上限 3）",
            "detected_at": "2026-12-13T05:28:58Z",
            "tier": "batch",
        },
        {
            "seq": 2,
            "id": "slots_reminder:13:2026-12-14T08",
            "kind": "slots_reminder",
            "ref": "並行名額",
            "summary": "名額空 2 個、研究單 0 張（patrol 08:00 判定 exit 13）",
            "detected_at": "2026-12-14T00:01:00Z",
            "tier": "now",
        },
        {
            "seq": 3,
            "id": "pr:1",
            "kind": "pr_opened",
            "ref": "PR #1",
            "summary": "open PR：x",
            "detected_at": "2026-12-14T00:02:00Z",
            "tier": "batch",
        },
    ]
    out = wake_replay.classify(events, set())
    # #1582 decision 7683545095: both now, recomputed (not 照存下分級); pr_opened batch.
    assert [e["tier"] for e in out] == ["now", "now", "batch"]
    assert not any(e.get("replayed") is False for e in out)


# --- PR #1590 review 7685559250: held in the daily window, and not read ---------------


@pytest.mark.parametrize("slots_exit", [13, 11])
def test_a_verdict_held_in_the_daily_window_reminds_after_it(
    mon: Harness, slots_exit: int
) -> None:
    """20:00 judged 13 (or 11); a patrol in the window at 22:00 prints it only (exit 0,
    held daily); 23:3x has the 23 o'clock reminder."""
    _monitor(mon)
    _verdict(mon, NOW + 30, slots_exit=slots_exit)
    _monitor(mon, at=NOW + 60)
    _verdict(mon, NOW + 2 * HOUR, slots_exit=slots_exit, exit_code=0, held="daily")
    _monitor(mon, at=NOW + 2 * HOUR + 60)
    _monitor(mon, at=NOW + 3 * HOUR + 31 * 60)
    ids = [e["id"] for e in _slot_events(mon)]
    assert ids == [
        f"slots_reminder:{slots_exit}:2026-10-25T20",
        f"slots_reminder:{slots_exit}:2026-10-25T23",
    ]


def _daily_log(mon: Harness, *ends: tuple[str, str, str]) -> None:
    """What `docker exec … grep` prints of the evening's log: (start, end, status)."""
    text = "".join(
        f"===== 2026-10-25T{start}:03+08:00 start job=daily trigger=scheduler "
        f'date=default force=False\n  "status": "{status}"\n'
        f"===== 2026-10-25T{end}:20+08:00 end exit=0 seconds=9\n"
        for start, end, status in ends
    )
    mon.write("docker_scheduler.txt", "abc123\n")
    mon.write("docker_exec.txt", text)


def _gate_reads(mon: Harness) -> int:
    return sum("grep -E" in call for call in mon.calls("docker"))


def test_the_evening_opened_by_the_daily_reminds_before_23_30(mon: Harness) -> None:
    """#1838: 21:40 the daily runs: held. 21:58 it succeeded: the reminder, and the log is
    not read again until 22:50. 22:51 held; 23:02, after the 23:00 round, open again."""
    base = NOW + HOUR  # 21:00 Taipei
    _monitor(mon)
    _verdict(mon, NOW + 30, exit_code=0, held="daily")
    _daily_log(mon)
    _monitor(mon, at=base + 40 * 60)
    assert _slot_events(mon) == [] and _gate_reads(mon) == 1
    _daily_log(mon, ("21:30", "21:57", "success"))
    _monitor(mon, at=base + 58 * 60)
    _monitor(mon, at=base + 61 * 60)
    assert _gate_reads(mon) == 2
    _monitor(mon, at=base + 111 * 60)
    assert _gate_reads(mon) == 3
    _daily_log(mon, ("21:30", "21:57", "success"), ("23:00", "23:00", "skipped"))
    _monitor(mon, at=base + 122 * 60)
    assert [e["id"][-2:] for e in _slot_events(mon)] == ["21", "22", "23"]


def test_a_docker_that_fails_keeps_the_monitor_polling_and_held(mon: Harness) -> None:
    _monitor(mon)
    _verdict(mon, NOW + 30)
    mon.write("docker_down", "")
    _monitor(mon, at=NOW + 2 * HOUR)
    assert _slot_events(mon) == []


def _unread(h: Harness, at: int, judged_at: int, **fields) -> None:
    """A patrol at AT that could not judge the slots kept the verdict judged at
    JUDGED_AT (slots.verdict_doc)."""
    _verdict(h, judged_at, **fields)
    path = h.data / "logs" / "slots-verdict.json"
    doc = json.loads(path.read_text("utf-8"))
    doc["unread_at"] = datetime.fromtimestamp(at, timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    doc["unread_exit"] = 0
    path.write_text(json.dumps(doc), "utf-8")


def test_a_verdict_not_read_after_13_still_reminds(mon: Harness) -> None:
    _monitor(mon)
    _verdict(mon, NOW + 30)
    _monitor(mon, at=NOW + 60)
    _unread(mon, NOW + 600, NOW + 30)
    _monitor(mon, at=NOW + HOUR)
    assert [e["id"] for e in _slot_events(mon)] == [
        "slots_reminder:13:2026-10-25T20",
        "slots_reminder:13:2026-10-25T21",
    ]


def test_a_verdict_not_read_for_more_than_a_day_is_stale(mon: Harness) -> None:
    _unread(mon, NOW - 60, NOW - 86400 - 1)
    out = _monitor(mon).stdout
    assert _slot_events(mon) == []
    assert "slots_verdict=stale" in out


# --- #1892: nothing to open, one reminder a day ----------------------------------------

DAY = 86400
# 2026-10-26 09:00 台北; NOW is 2026-10-25 20:00.
NINE = NOW + 13 * HOUR
SEARCHED = {"valid": True, "url": "https://example.com/c/900", "reason": None}
CHANGED = {"valid": False, "url": "https://example.com/c/900", "reason": "變了"}


def _reminder_ids(h: Harness) -> list[str]:
    return [e["id"] for e in _slot_events(h) if e["kind"] == "slots_reminder"]


def test_a_search_that_holds_reminds_once_a_day_from_nine(mon: Harness) -> None:
    _monitor(mon)
    for day in (0, DAY):
        _verdict(mon, NINE + day - 2 * HOUR, no_topic=SEARCHED)
        _monitor(mon, at=NINE + day - 60)  # 08:59
        assert len(_reminder_ids(mon)) == day // DAY
        for later in (0, HOUR):
            _monitor(mon, at=NINE + day + later)
    assert _reminder_ids(mon) == [
        "slots_reminder:13:2026-10-26",
        "slots_reminder:13:2026-10-27",
    ]
    event = _slot_events(mon)[-1]
    assert event["tier"] == "now" and SEARCHED["url"] in event["summary"]


def test_a_search_that_ended_reminds_hourly_from_the_next_poll(mon: Harness) -> None:
    _monitor(mon)
    _verdict(mon, NINE - 60, no_topic=SEARCHED)
    _monitor(mon, at=NINE)
    _monitor(mon, at=NINE + HOUR)
    _verdict(mon, NINE + HOUR + 60, no_topic=CHANGED)
    _monitor(mon, at=NINE + HOUR + 120)
    _monitor(mon, at=NINE + 2 * HOUR)
    assert _reminder_ids(mon) == [
        "slots_reminder:13:2026-10-26",
        "slots_reminder:13:2026-10-26T10",
        "slots_reminder:13:2026-10-26T11",
    ]


def _reminder(at: int, now: int, seen=(), **fields) -> tuple[list[str], str]:
    """slot_reminders' ids and note at NOW for a 13 judged at AT."""
    eq = _eq()
    doc = {"at": eq.iso(at), "exit": 13, "slots_exit": 13, **fields}
    events, note = eq.slot_reminders(doc, {}, now, 1, False, set(seen))
    return [e["id"] for e in events], note


def test_a_day_with_an_hourly_reminder_has_no_daily_one() -> None:
    """Searched after the hour's reminder: the next one is tomorrow's, 33 hours after a
    patrol at midnight, though that verdict is over a day old (NO_TOPIC_VERDICT_TTL).
    An id that is not text (a damaged line of the queue) stops nothing."""
    midnight = NINE - 9 * HOUR
    seen = [None, "slots_reminder:13:2026-10-26T00", "slots_reminder:11:2026-10-27T08"]
    for now in range(midnight + HOUR, NINE + DAY, HOUR):
        assert _reminder(midnight, now, seen, no_topic=SEARCHED) == ([], "")
    ids, _ = _reminder(midnight, NINE + DAY, seen, no_topic=SEARCHED)
    assert ids == ["slots_reminder:13:2026-10-27"]


@pytest.mark.parametrize("no_topic", [SEARCHED, CHANGED])
def test_a_search_does_not_keep_a_dead_verdict_alive(no_topic) -> None:
    """8 days with a record, a day more than it holds; exit 11 is stale after one."""
    old = NINE - 8 * DAY
    assert len(_reminder(old, NINE, no_topic=no_topic)[0]) == 1
    assert _reminder(old - 1, NINE, no_topic=no_topic) == ([], "slots_verdict=stale")
    ids, note = _reminder(NINE - DAY - 1, NINE, no_topic=no_topic, slots_exit=11)
    assert (ids, note) == ([], "slots_verdict=stale")


def _write_verdict(logs, at: int, no_topic: dict, judged: bool = True) -> None:
    """As patrol.sh does at AT; not JUDGED: GitHub was not read."""
    sys.path.insert(0, str(OPS))
    try:
        import slots
    finally:
        sys.path.remove(str(OPS))
    fields = logs / "fields.json"
    row = {"slots_exit": 13, "free": 2, "research_open": 0, "dispatchable": []}
    fields.write_text(json.dumps(row) if judged else "", "utf-8")
    slots.write_verdict(
        str(logs), at, 13 if judged else 0, str(fields), False, no_topic
    )


def _poll(logs, now: int) -> list[str]:
    """One record() at NOW: the ids of the slots_reminder events in the queue."""
    eq = _eq()
    eq.record(logs, now, None, None, None)
    events = eq._lines(logs / "events.jsonl")
    return [e["id"] for e in events if e.get("kind") == "slots_reminder"]


@pytest.mark.parametrize(
    ("no_topic", "times"),
    [
        # The record holds: once a day goes on. It ended: hourly, at once.
        (SEARCHED, ["2026-10-27", "2026-10-28", "2026-10-29"]),
        (CHANGED, ["2026-10-27T10", "2026-10-28T09", "2026-10-29T09"]),
    ],
)
def test_github_not_read_does_not_stop_the_reminders(tmp_path, no_topic, times) -> None:
    """PR #1893 review 8057586690 must-fix 1: judged on the first day at 08:30, the patrol
    of the second at 09:01 did not read GitHub and kept the judged at."""
    _write_verdict(tmp_path, NINE - HOUR // 2, SEARCHED)
    assert _poll(tmp_path, NINE) == ["slots_reminder:13:2026-10-26"]
    if no_topic is SEARCHED:
        _poll(tmp_path, NINE + DAY)
    _write_verdict(tmp_path, NINE + DAY + 60, no_topic, judged=False)
    for later in (DAY + HOUR, 2 * DAY, 3 * DAY):
        ids = _poll(tmp_path, NINE + later)
    assert ids[1:] == [f"slots_reminder:13:{t}" for t in times]


def test_a_poll_after_an_hourly_reminder_adds_no_daily_one(tmp_path) -> None:
    """record() gives slot_reminders the ids of the queue."""
    _write_verdict(tmp_path, NINE - 60, CHANGED)
    hourly = ["slots_reminder:13:2026-10-26T09"]
    assert _poll(tmp_path, NINE) == hourly
    _write_verdict(tmp_path, NINE + 60, SEARCHED)
    assert _poll(tmp_path, NINE + HOUR) == hourly
    assert _poll(tmp_path, NINE + DAY) == [*hourly, "slots_reminder:13:2026-10-27"]


def test_exit_11_and_the_slots_event_come_at_once_while_a_search_holds(
    mon: Harness,
) -> None:
    _monitor(mon)
    three_oclock = NINE - 6 * HOUR
    _verdict(mon, three_oclock, no_topic=SEARCHED)
    mon.answer("orca_worktree_list", _worktrees("task/316-a"))
    _monitor(mon, at=three_oclock + 60)
    assert [(e["kind"], e["tier"]) for e in _slot_events(mon)] == [("slots", "now")]
    _verdict(mon, three_oclock, 11, dispatchable=[33], no_topic=SEARCHED)
    _monitor(mon, at=three_oclock + 120)
    _monitor(mon, at=three_oclock + HOUR)
    assert _reminder_ids(mon) == [
        "slots_reminder:11:2026-10-26T03",
        "slots_reminder:11:2026-10-26T04",
    ]


@pytest.mark.parametrize("no_topic", [None, True, {}, {"valid": "yes"}, CHANGED])
def test_a_verdict_without_a_valid_search_reminds_hourly(no_topic) -> None:
    for now, hour in ((NINE - 6 * HOUR, "03"), (NINE, "09"), (NINE + HOUR, "10")):
        ids, _ = _reminder(NINE - 7 * HOUR, now, no_topic=no_topic)
        assert ids == [f"slots_reminder:13:2026-10-26T{hour}"]


# --- #1894: a commitment past due wakes the coordinator --------------------------------


def _iso(at: int) -> str:
    return datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _add(cid: str, due: int | None, **fields) -> dict:
    """The line commit.sh add writes."""
    return {
        "type": "add",
        "id": cid,
        "issue": 1746,
        "due": None if due is None else _iso(due),
        "text": f"{cid} 的內容",
        "url": f"https://github.com/YiCheng0608/stock-lab/issues/1746#issuecomment-{cid[1:]}",
        "at": _iso(NOW - DAY),
        "session_id": "coord",
        **fields,
    }


def _kept(cid: str) -> dict:
    return {"type": "done", "id": cid, "at": _iso(NOW), "session_id": "s", "url": None}


def _commit(logs, *lines) -> None:
    """Write the commitments file: a dict as its JSON line, a string as it is."""
    text = "".join(
        line if isinstance(line, str) else json.dumps(line) + "\n" for line in lines
    )
    (logs / "commitments.jsonl").write_text(text, "utf-8")


def _due(logs, *times: int) -> list[str]:
    """record() at each of TIMES; the commitment_due ids of the queue, without the kind."""
    eq = _eq()
    for now in times:
        eq.record(logs, now, None, None, None)
    events = eq._lines(logs / "events.jsonl")
    kind = "commitment_due"
    return [e["id"].removeprefix(f"{kind}:") for e in events if e.get("kind") == kind]


def test_a_commitment_past_due_is_an_event_once_and_again_each_day(tmp_path) -> None:
    due = NOW + HOUR
    _commit(tmp_path, _add("c7", due), _add("c8", None), _add("c9", due + 30 * DAY))
    first, second, third = (f"c7:{_iso(due)}:{n}" for n in (1, 2, 3))
    assert _due(tmp_path, NOW, due - 1) == []
    assert _due(tmp_path, due) == [first]
    assert _due(tmp_path, due + 60, due + 5 * HOUR, due + DAY - 1) == [first]
    assert _due(tmp_path, due + DAY, due + DAY + 60) == [first, second]
    # Down for days: the reminder of now, not one for each day missed.
    assert _due(tmp_path, due + 5 * DAY + 60) == [first, second, f"c7:{_iso(due)}:6"]
    assert third not in _due(tmp_path, due + 5 * DAY + 120)
    events = [e for e in _eq()._lines(tmp_path / "events.jsonl")]
    assert [e["tier"] for e in events] == ["now"] * 3
    assert events[0]["ref"] == "#1746" and events[0]["at"] == _iso(due)
    assert events[0]["url"].endswith("#issuecomment-7")
    assert events[0]["summary"] == "承諾 c7 到期（台北 2026-10-25 21:00）：c7 的內容"
    assert "已過 1 天仍未兌現" in events[1]["summary"]


def test_marking_the_event_done_does_not_keep_the_commitment(tmp_path) -> None:
    """--done of the event is not commit.sh done: the next day's reminder comes."""
    _commit(tmp_path, _add("c7", NOW))
    (first,) = _due(tmp_path, NOW)
    _eq().done(tmp_path, NOW + 60, "coord", ["1"])
    assert _due(tmp_path, NOW + HOUR) == [first]
    assert _due(tmp_path, NOW + DAY) == [first, f"c7:{_iso(NOW)}:2"]


def test_a_commitment_kept_or_replaced_has_no_event(tmp_path) -> None:
    lines = [_add("c1", NOW), _add("c2", NOW), _kept("c1")]
    lines.append(_add("c3", NOW + HOUR, replaces=["c2"]))
    _commit(tmp_path, *lines)
    assert _due(tmp_path, NOW, NOW + 60) == []
    # Kept after its first event: no second one.
    third = f"c3:{_iso(NOW + HOUR)}:1"
    assert _due(tmp_path, NOW + HOUR) == [third]
    _commit(tmp_path, *lines, _kept("c3"))
    assert _due(tmp_path, NOW + HOUR + DAY) == [third]


def test_a_commitment_moved_after_its_event_has_a_new_one(tmp_path) -> None:
    """Replaced by a new id, or its due edited by hand: the old key stops neither."""
    old = _add("c1", NOW)
    ids = _due_after(tmp_path, [old], NOW)
    ids += _due_after(tmp_path, [old, _add("c2", NOW + 60, replaces=["c1"])], NOW + 60)
    ids += _due_after(tmp_path, [_add("c1", NOW + 120)], NOW + 120)
    assert ids == [
        f"c1:{_iso(NOW)}:1",
        f"c2:{_iso(NOW + 60)}:1",
        f"c1:{_iso(NOW + 120)}:1",
    ]


def _due_after(logs, lines: list, now: int) -> list[str]:
    """The ids a poll at NOW adds with the file as LINES."""
    before = _due(logs)
    _commit(logs, *lines)
    return _due(logs, now)[len(before) :]


def test_commitments_due_together_are_an_event_each_and_one_wake(mon: Harness) -> None:
    _monitor(mon)
    calls, sends = _gh_per_poll(mon), len(_sends(mon))
    logs = mon.data / "logs"
    _commit(logs, _add("c2", NOW + 60), _add("c1", NOW + 30))
    _monitor(mon, at=NOW + 60)
    ids = [e["id"].split(":")[1] for e in _records(mon, "event")]
    assert ids[-2:] == ["c1", "c2"]
    assert len(_sends(mon)) == sends + 1
    assert _gh_per_poll(mon) == 2 * calls  # AC-4: none of its own
    _monitor(mon, at=NOW + 120)
    assert len(_sends(mon)) == sends + 1


def test_the_container_monitor_reads_the_commitments_beside_the_queue(
    mon: Harness,
) -> None:
    """commit.sh writes them in the host directory mounted as --queue-dir, not in the
    volume of the job logs."""
    _, queue = _container(mon)
    _commit(queue, _add("c7", NOW))
    _commit(mon.data / "logs", _add("c8", NOW))
    _monitor(mon, "--queue-dir", queue.as_posix())
    assert _due(queue) == [f"c7:{_iso(NOW)}:1"]


def test_a_commitment_due_in_the_daily_window_waits_for_it(mon: Harness) -> None:
    """NOW is 20:00. Due 21:45: nothing while the evening is held; the first poll after
    the daily succeeded (21:58) records it, and 23:31 does not again."""
    due = NOW + HOUR + 45 * 60
    logs = mon.data / "logs"
    _commit(logs, _add("c7", due))
    _daily_log(mon)
    _monitor(mon, at=due)
    assert _due(logs) == []
    _daily_log(mon, ("21:30", "21:57", "success"))
    _monitor(mon, at=due + 13 * 60)
    _monitor(mon, at=NOW + 3 * HOUR + 31 * 60)
    assert _due(logs) == [f"c7:{_iso(due)}:1"]


def test_a_daily_that_opens_nothing_holds_it_to_the_end_of_the_window(
    mon: Harness,
) -> None:
    """The second day's reminder came due in the window: that one is recorded at 23:30."""
    due = NOW + 2 * HOUR - DAY
    logs = mon.data / "logs"
    _commit(logs, _add("c7", due))
    mon.write("docker_down", "")
    _monitor(mon, at=NOW + HOUR + 30 * 60)
    _monitor(mon, at=NOW + 3 * HOUR + 30 * 60 - 1)
    assert _due(logs) == []
    _monitor(mon, at=NOW + 3 * HOUR + 30 * 60)
    assert _due(logs) == [f"c7:{_iso(due)}:2"]


def _others(h: Harness) -> list[str]:
    return [i for i in _ids(h) if not i.startswith("commitment_due:")]


@pytest.mark.parametrize(
    ("lines", "due", "logged"),
    [
        (None, [], "沒有承諾檔"),
        ([_add("c1", NOW), "不是 JSON\n", _add("c2", NOW)], ["c1", "c2"], "第 2 列"),
        ([_add("c1", NOW), '{"type": "add", "id": "c2", "du'], ["c1"], "第 2 列"),
        ([_add("c1", NOW), {**_add("c2", NOW), "due": "明天"}], ["c1"], "第 2 列"),
        # Read, with fields of another type, or text UTF-8 cannot hold (a lone surrogate).
        (
            [
                _add("c1", NOW, issue=None, url=5, after=7),
                _add("c2", NOW, text="\ud800"),
            ],
            ["c1", "c2"],
            None,
        ),
        ([{**_add("c1", NOW), "due": "2026-1-5T1:2:3Z"}], ["c1"], None),
        ([], [], None),
    ],
)
def test_a_commitments_file_not_read_costs_its_own_events_alone(
    mon: Harness, lines, due, logged
) -> None:
    if lines is None:
        (mon.data / "logs" / "commitments.jsonl").unlink()
    else:
        _commit(mon.data / "logs", *lines)
    _monitor(mon)
    _monitor(mon, at=NOW + 60)
    assert [i.split(":")[0] for i in _due(mon.data / "logs")] == due
    assert _others(mon)[:3] == ["pr:324", f"ci:324:{'c' * 12}:1:success", "comment:9"]
    assert (mon.data / "logs" / "monitor-heartbeat.json").exists()
    log = _log_lines(mon, "commitments_failed")
    assert len(log) == (logged is not None)  # once, not every poll
    assert logged is None or logged in log[0]


def test_commitments_that_cannot_be_loaded_or_opened_stop_no_poll(mon: Harness) -> None:
    path = mon.data / "logs" / "commitments.jsonl"
    path.unlink()
    path.mkdir()
    _monitor(mon)
    (mon.ops / "commitments.py").write_text("import no_such_module\n", "utf-8")
    _monitor(mon, at=NOW + 60)
    first, second = _log_lines(mon, "commitments_failed")
    assert "IsADirectoryError" in first or "PermissionError" in first
    assert "ModuleNotFoundError" in second
    assert "pr:324" in _ids(mon)
    path.rmdir()


def test_a_file_read_again_is_an_event_on_the_next_poll(tmp_path) -> None:
    """Half written in one poll, whole in the next: what was skipped is not lost."""
    whole = json.dumps(_add("c1", NOW)) + "\n"
    _commit(tmp_path, whole[:40])
    assert _due(tmp_path, NOW) == []
    _commit(tmp_path, whole)
    assert _due(tmp_path, NOW + 60) == [f"c1:{_iso(NOW)}:1"]


@pytest.mark.parametrize("explore", [False, True])
def test_a_request_for_topics_due_wakes_once_with_no_gh(
    mon: Harness, explore: bool
) -> None:
    """#1969 AC-4: from topic_request.py's file and the state patrol.sh last read. What is
    an event and what is not: test_topic_request.py."""
    _monitor(mon)
    calls, sends = _gh_per_poll(mon), len(_sends(mon))
    logs = mon.data / "logs"
    state = {"candidates": [], "research": [], "decision": "700"}
    stamp = {"request_id": "r1", "at": _iso(NOW if explore else NOW - DAY)}
    taken = {"type": "taken", "state": state, "note": "x", **stamp}
    ended = {"type": "result", "outcome": "proposal", "text": "x", **stamp}
    expected = "topic_due:day:2026-10-25"
    if explore:
        ended.update(
            searched=["甲", "乙", "丙"], searched_on="2026-10-25", no_next="退題"
        )
        expected = "topic_due:explore:r1:2026-10-25"
    lines = [json.dumps(r) + "\n" for r in (taken, ended)]
    (logs / "topic-request.jsonl").write_text("".join(lines), "utf-8")
    seen = {"at": _iso(NOW), "state": state, "unread": None}
    (logs / "topic-state.json").write_text(json.dumps(seen), "utf-8")
    for at in (60, 120):
        _monitor(mon, at=NOW + at)
        assert _ids(mon)[-1] == expected
        assert len(_sends(mon)) == sends + 1
    assert _gh_per_poll(mon) == 3 * calls


def test_a_topic_record_that_breaks_the_rule_costs_no_other_event(
    mon: Harness,
) -> None:
    """Read as valid, and OverflowError once its time is written in Taipei (PR #1972
    review 8182022473)."""
    logs = mon.data / "logs"
    state = {"candidates": [], "research": [], "decision": "700"}
    stamp = {"request_id": "r1", "at": _iso(NOW - DAY)}
    batch = {"data": "a", "gap": "b", "owner": "c", "at": "9999-12-31T20:00:00Z"}
    taken = {"type": "taken", "state": state, "note": "x", **stamp}
    ended = {"type": "result", "outcome": "proposal", "text": "x", **stamp}
    ended["next"] = batch
    lines = [json.dumps(r) + "\n" for r in (taken, ended)]
    (logs / "topic-request.jsonl").write_text("".join(lines), "utf-8")
    seen = {"at": _iso(NOW), "state": state, "unread": None}
    (logs / "topic-state.json").write_text(json.dumps(seen), "utf-8")
    _monitor(mon)
    assert "pr:324" in _ids(mon)
    assert not any(i.startswith("topic_due:") for i in _ids(mon))
    doc = json.loads((logs / "monitor-state.json").read_text("utf-8"))
    assert "OverflowError" in doc["topics_problem"]


# --- what each call of a poll took (#1613) -------------------------------------------
# 12-17: polls 5 to 15 minutes apart, worktrees=failed / terminals=failed with no reason.
def _calls(h: Harness) -> dict[str, tuple[float, str]]:
    """The last calls line of monitor.log: {name: (seconds, result)}, poll_s among them."""
    [*_, line] = _log_lines(h, "calls")
    fields = dict(f.split("=", 1) for f in line.split()[3:])
    out = {"poll_s": (float(fields.pop("poll_s")), "")}
    for name, value in fields.items():
        seconds, result = value.split(":", 1)
        out[name] = (float(seconds), result)
    return out


@needs_exec_orca
def test_each_poll_logs_what_each_call_took(mon: Harness) -> None:
    """AC-1: a calls line after the poll line, each outside call's seconds and result: gh,
    the Orca listings (and wake_listener's own orca calls), event_queue.py, the waker. A
    slow call shows its time."""
    _engineer(mon, wait=None)
    mon.write("gh_pr_list.sleep", "1")
    _monitor(mon)
    lines = (mon.data / "logs" / "monitor.log").read_text("utf-8").splitlines()
    assert lines[-1].split()[1:3] == ["calls", "mode=wake"], lines[-2:]
    assert lines[-2].split()[1] == "poll"
    calls = _calls(mon)
    for name in (
        "gh_pr_list",
        "gh_api",
        "worktrees",
        "terminals",
        "terminal_list",
        "terminal_show",
        "eq_stale",
        "eq_since",
        "eq_record",
        "eq_note-wake",
        "eq_beat",
        "waker",
    ):
        assert calls[name][1] == "ok", (name, calls)
    assert 1.0 <= calls["gh_pr_list"][0] < 10
    assert calls["poll_s"][0] >= calls["gh_pr_list"][0]
    assert "source_stock_lab_events" in calls


def test_a_failed_listing_says_why(mon: Harness) -> None:
    """AC-1: worktrees=failed carries orca's exit code and its last stderr line."""
    mon.write("orca_worktree_list.hook", "echo 'Orca is not running' >&2; exit 0\n")
    mon.answer("orca_worktree_list", {"ok": False, "error": {"code": "x"}})
    out = _monitor(mon).stdout
    assert "worktrees=failed(exit 1: Orca is not running)" in out, out
    assert _calls(mon)["worktrees"][1] == "exit1"


@needs_exec_orca
@pytest.mark.parametrize("listing", ["worktree_list", "terminal_list"])
def test_a_hung_listing_holds_up_neither_the_events_nor_the_wake(
    mon: Harness, listing: str
) -> None:
    """AC-3: orca worktree list or terminal list hangs. It ends at MONITOR_LIST_TIMEOUT,
    beside the gh calls, not at the gh timeout after them (before #1613: 120 s each, 12-17
    polls 5 to 15 minutes apart): the GitHub events are recorded and the wake is sent
    within the poll."""
    _engineer(mon, wait=None)
    mon.write(f"orca_{listing}.hook", "sleep 40\n")
    started = time.monotonic()
    result = mon.run(
        "monitor.sh",
        "--once",
        MONITOR_NOW=str(NOW),
        MONITOR_CALL_TIMEOUT="30",
        MONITOR_LIST_TIMEOUT="2",
    )
    took = time.monotonic() - started
    assert result.returncode == 0, result.stdout + result.stderr
    assert took < 14, took
    name = "worktrees" if listing == "worktree_list" else "terminals"
    assert f"{name}=failed(timeout 2s)" in result.stdout, result.stdout
    assert "wake=sent terminal=term_coord" in result.stdout
    assert {"pr:324", "comment:9"} <= set(_ids(mon))
    seconds, outcome = _calls(mon)[name]
    assert outcome == "timeout" and 2 <= seconds < 9, (seconds, outcome)


def test_a_bad_list_timeout_is_refused(mon: Harness) -> None:
    result = mon.run("monitor.sh", "--once", MONITOR_LIST_TIMEOUT="0")
    assert result.returncode == 64 and "MONITOR_LIST_TIMEOUT" in result.stderr


@needs_exec_orca
def test_the_terminal_calls_done_before_the_listing_is_killed_are_kept(
    mon: Harness,
) -> None:
    """#1613 review: terminal show hangs and monitor.sh's MONITOR_LIST_TIMEOUT kills
    wake_listener.py --terminals before its own budget: the terminal_list it finished is
    still on the calls line (each call line is written as it ends), so the slow step can
    be told."""
    _engineer(mon, wait=None)
    mon.write("orca_terminal_show.hook", "sleep 40\n")
    result = mon.run(
        "monitor.sh", "--once", MONITOR_NOW=str(NOW), MONITOR_LIST_TIMEOUT="4"
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "terminals=failed(timeout 4s)" in result.stdout, result.stdout
    calls = _calls(mon)
    assert calls["terminals"][1] == "timeout"
    assert calls["terminal_list"][1] == "ok", calls
    assert "terminal_show" not in calls
