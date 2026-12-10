"""The codebase-memory daemon that blocks the master index steps (Issue #1469).

codebase-memory 0.10.8 refuses a CLI run while a daemon started by another session's MCP is
active ("…an active pre-coordination or unverified CBM daemon is running"), and has no
setting that lets the two coexist. cbm_call then names the daemon's session and what to do:
an engineer session whose PR is merged is ended by close_task.sh <issue>; the coordinator,
or an engineer still at work, needs the user to kill the daemon. The scripts kill nothing.

Neither the real engine nor the real process table is reached: the CLI is the fake of
test_coordinator_scripts (FAKE_CBM_PY, its cbm_<tool>.raw / .rc answers), and ps is a fake
first on PATH that prints <fake>/ps_table.txt as `ps -axo pid=,ppid=,command=` would.
"""

# The fixtures h, close and dispatch come from test_coordinator_scripts; pytest hands them
# over by parameter name, which ruff reads as a redefinition.
# ruff: noqa: F811

from __future__ import annotations

import pytest
from test_coordinator_scripts import (  # noqa: F401  (h, close, dispatch are fixtures)
    Harness,
    _dispatch,
    _json_line,
    close,
    dispatch,
    h,
)

_LIB = 'script_dir="$1"; shift; . "$script_dir/coordinator_lib.sh"; '

# The engine's text, as codebase-memory 0.10.8 prints it (#1440 7592668544).
BLOCKED = (
    "codebase-memory-mcp: CBM CLI could not start because an active pre-coordination "
    "or unverified CBM daemon is running. Close all CBM sessions and commands, then retry.\n"
)

FAKE_PS = r"""#!/usr/bin/env bash
printf '%s\n' "$*" >>"$FAKE_DIR/ps_calls.log"
[ "$*" = "-axo pid=,ppid=,command=" ] || exit 1
cat "$FAKE_DIR/ps_table.txt" 2>/dev/null
"""

CBM = "/Users/me/.local/bin/codebase-memory-mcp"
ENGINEER = (
    "claude --model claude-opus-5-5 --effort medium --settings "
    '{"permissions":{"additionalDirectories":["/Users/me/t1436/task"]}}'
)
COORDINATOR = "claude --model claude-opus-5-5 --effort xhigh --autocompact 400k"


def _table(claude: str | None, daemon: bool = True) -> str:
    """A process table: zsh 600 → claude 700 → MCP 800 → daemon 900, plus noise."""
    rows = ["    1     0 /sbin/launchd", "  600     1 -zsh"]
    if claude is not None:
        rows.append(f"  700   600 {claude}")
        rows.append(f"  800   700 {CBM}")
    else:
        rows.append(f"  800     1 {CBM}")
    if daemon:
        rows.append(f"  900   800 {CBM} --cbm-daemon-internal")
    # Another session's MCP server, a client of the daemon, not its parent.
    rows.append(f"  950   600 {CBM}")
    return "\n".join(rows) + "\n"


def _blocked(h: Harness, tool: str, table: str) -> None:
    (h.bin / "ps").write_text(FAKE_PS, encoding="utf-8", newline="\n")
    (h.bin / "ps").chmod(0o755)
    h.write("ps_table.txt", table)
    h.write(f"cbm_{tool}.raw", BLOCKED)
    h.write(f"cbm_{tool}.rc", "1")


def _call(h: Harness) -> str:
    result = h.run_bash(
        _LIB + 'cbm_call index_status "{}"; echo "rc=$?"; printf "%s" "$cbm_error"',
        h.ops.as_posix(),
    )
    assert result.returncode == 0, result.stderr
    first, _, error = result.stdout.partition("\n")
    assert first == "rc=1", result.stdout
    return error


# cbm_error: the last two lines that are not level= (the fake's hint: line, then the
# engine's text), newlines as spaces.
ENGINE_MESSAGE = (
    "codebase-memory CLI index_status 結束碼 1：hint: fake daemon " + BLOCKED[:-1] + " "
)


def test_a_merged_engineers_daemon_says_close_task(h: Harness) -> None:
    _blocked(h, "index_status", _table(ENGINEER))
    h.write("branches.txt", "task/1436-old-task\n")
    h.answer("gh_pr_list", [{"number": 1468}])
    error = _call(h)
    assert error.startswith(ENGINE_MESSAGE), error
    assert "daemon PID 900" in error and "#1436 工程師 session" in error
    assert "claude PID 700" in error and "PR #1468 已合併" in error
    assert "`close_task.sh 1436`" in error
    assert "kill" not in error
    assert any("--head task/1436-old-task --state merged" in c for c in h.calls("gh"))


def test_a_working_engineers_daemon_says_the_user_kills_it(h: Harness) -> None:
    _blocked(h, "index_status", _table(ENGINEER))
    h.write("branches.txt", "task/1436-old-task\n")
    h.answer("gh_pr_list", [])
    error = _call(h)
    assert error.startswith(ENGINE_MESSAGE), error
    assert "daemon PID 900" in error and "#1436 工程師 session" in error
    assert "還在做：task/1436-old-task" in error
    assert "請使用者在統籌 session 打 `! kill 900`" in error
    assert "close_task.sh" not in error


def test_the_coordinators_daemon_says_the_user_kills_it(h: Harness) -> None:
    _blocked(h, "index_status", _table(COORDINATOR))
    error = _call(h)
    assert error.startswith(ENGINE_MESSAGE), error
    assert "daemon PID 900 的上層是統籌" in error and "claude PID 700" in error
    assert "請使用者在統籌 session 打 `! kill 900`" in error
    assert "close_task.sh" not in error
    # No engineer, no PR to look up.
    assert not [c for c in h.calls("gh") if c.startswith("pr list")]


@pytest.mark.parametrize(
    "table",
    [_table(COORDINATOR, daemon=False), _table(None), ""],
    ids=["no-daemon", "no-claude-above", "no-ps-output"],
)
def test_no_daemon_or_no_session_above_keeps_the_engines_message(
    h: Harness, table: str
) -> None:
    _blocked(h, "index_status", table)
    assert _call(h) == ENGINE_MESSAGE
    assert h.calls("ps") == ["-axo pid=,ppid=,command="]


def test_another_failure_never_reads_the_process_table(h: Harness) -> None:
    _blocked(h, "index_status", _table(COORDINATOR))
    h.write("cbm_index_status.raw", "segfault\n")
    assert _call(h) == (
        "codebase-memory CLI index_status 結束碼 1：hint: fake daemon segfault "
    )
    assert h.calls("ps") == []


def test_dispatch_names_the_daemons_session(dispatch: Harness) -> None:
    _blocked(dispatch, "query_graph", _table(ENGINEER))
    dispatch.write("branches.txt", "task/1436-old-task\n")
    dispatch.answer("gh_pr_list", [{"number": 1468}])
    result = _dispatch(dispatch)
    assert result.returncode == 1, result.stdout + result.stderr
    line = _json_line(result)
    assert line["index"] == "failed" and line["sent"] is False
    assert line["error"].startswith(
        "索引驗證：codebase-memory CLI query_graph 結束碼 1"
    )
    assert "`close_task.sh 1436`" in line["error"]


def test_close_task_names_the_daemons_session(close: Harness) -> None:
    _blocked(close, "index_status", _table(COORDINATOR))
    result = close.close_task(close.extra)
    assert result.returncode == 3, result.stdout + result.stderr
    line = _json_line(result)
    assert line["error"].startswith(
        "索引步驟：codebase-memory CLI index_status 結束碼 1"
    )
    assert "daemon PID 900 的上層是統籌" in line["error"]
    assert "`! kill 900`" in line["error"]
    assert "worktree_removed" in line["steps"]
