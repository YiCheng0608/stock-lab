"""The codebase-memory daemon that blocks the master index steps (Issue #1469).

codebase-memory 0.10.8's CLI joins the running daemon, but refuses one it cannot verify
("…an active pre-coordination or unverified CBM daemon is running"): a daemon whose cohort
lock files macOS's tmp_cleaner deleted at 0:00 while it ran, until that daemon exits.
cbm_call then names the daemon's session and what to do: an engineer session whose PR is
merged is ended by close_task.sh <issue>; any other session, or an engineer still at work,
needs the user to kill the daemon. The scripts kill nothing.

Neither the real engine nor the real process table is reached: the CLI is the fake of
test_coordinator_scripts (FAKE_CBM_PY, its cbm_<tool>.raw / .rc answers), and ps is a fake
first on PATH that prints <fake>/ps_table.txt as `ps -axo pid=,ppid=,command=` would.
"""

# The fixtures h, close and dispatch come from test_coordinator_scripts; pytest hands them
# over by parameter name, which ruff reads as a redefinition.
# ruff: noqa: F811

from __future__ import annotations

import os

import pytest
from test_coordinator_scripts import (  # noqa: F401  (h, close, dispatch are fixtures)
    Harness,
    _dispatch,
    _json_line,
    close,
    dispatch,
    h,
)

# The fake ps and the macOS process table it stands for; on Windows cbm_daemon_owners reads
# nothing (test_windows_keeps_the_engines_message runs the Windows branch everywhere).
pytestmark = pytest.mark.skipif(
    os.name == "nt", reason="the macOS process table; Windows reads none"
)

_LIB = 'script_dir="$1"; shift; . "$script_dir/coordinator_lib.sh"; '

# The engine's texts, as codebase-memory 0.10.8 prints them (#1440 7592668544; strings of
# the binary for the other one).
BLOCKED = (
    "codebase-memory-mcp: CBM CLI could not start because an active pre-coordination "
    "or unverified CBM daemon is running. Close all CBM sessions and commands, then retry.\n"
)
NOT_VERIFIED = (
    "codebase-memory-mcp: active daemon coordination could not be verified safely; "
    "retry after active CBM sessions exit\n"
)

FAKE_PS = r"""#!/usr/bin/env bash
printf '%s\n' "$*" >>"$FAKE_DIR/ps_calls.log"
[ "$*" = "-axo pid=,ppid=,command=" ] || exit 1
cat "$FAKE_DIR/ps_table.txt" 2>/dev/null
"""

# Git Bash's uname, for the Windows branch of is_windows.
FAKE_UNAME = r"""#!/usr/bin/env bash
echo MINGW64_NT-10.0-26100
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


def _blocked(h: Harness, tool: str, table: str, text: str = BLOCKED) -> None:
    (h.bin / "ps").write_text(FAKE_PS, encoding="utf-8", newline="\n")
    (h.bin / "ps").chmod(0o755)
    h.write("ps_table.txt", table)
    h.write(f"cbm_{tool}.raw", text)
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


def _message(text: str = BLOCKED) -> str:
    """cbm_error: the last two lines that are not level= (the fake's hint: line, then the
    engine's text), newlines as spaces."""
    return (
        "codebase-memory CLI index_status 結束碼 1：hint: fake daemon "
        + text[:-1]
        + " "
    )


ENGINE_MESSAGE = _message()
OTHER_SESSION = "daemon PID 900 的上層不是派工開的工程師 session（統籌"
RERUN = "再重跑被擋的腳本（close_task.sh 加 --pr <n>）"


def test_a_merged_engineers_daemon_says_close_task(h: Harness) -> None:
    _blocked(h, "index_status", _table(ENGINEER))
    h.write("branches.txt", "task/1436-old-task\n")
    h.answer("gh_pr_list", [{"number": 1468}])
    error = _call(h)
    assert error.startswith(ENGINE_MESSAGE + " → "), error
    assert "daemon PID 900" in error and "#1436 工程師 session" in error
    assert "claude PID 700" in error and "PR #1468 已合併" in error
    assert "`close_task.sh 1436`" in error and RERUN in error
    assert "kill" not in error
    assert any("--head task/1436-old-task --state merged" in c for c in h.calls("gh"))


def test_a_working_engineers_daemon_says_the_user_kills_it(h: Harness) -> None:
    _blocked(h, "index_status", _table(ENGINEER))
    h.write("branches.txt", "task/1436-old-task\n")
    h.answer("gh_pr_list", [])
    error = _call(h)
    assert error.startswith(ENGINE_MESSAGE + " → "), error
    assert "daemon PID 900" in error and "#1436 工程師 session" in error
    assert "還在做：task/1436-old-task 沒有已合併的 PR" in error
    assert "請使用者在統籌 session 打 `! kill 900`" in error and RERUN in error
    assert "close_task.sh 1436" not in error


def test_an_engineer_whose_pr_cannot_be_read_says_so(h: Harness) -> None:
    """#1476 review: a gh failure is not "no merged PR"; the advice stays the safe one."""
    _blocked(h, "index_status", _table(ENGINEER))
    h.write("branches.txt", "task/1436-old-task\n")
    h.write("gh_pr_list_fails", "")
    error = _call(h)
    assert "task/1436-old-task，查不到 PR 狀態（gh 失敗）" in error, error
    assert "還在做" not in error and "`! kill 900`" in error


def test_the_coordinators_daemon_says_the_user_kills_it(h: Harness) -> None:
    _blocked(h, "index_status", _table(COORDINATOR))
    error = _call(h)
    assert error.startswith(ENGINE_MESSAGE + " → "), error
    assert OTHER_SESSION in error and "claude PID 700" in error
    assert "請使用者在統籌 session 打 `! kill 900`" in error
    assert "close_task.sh 1" not in error
    # No engineer, no PR to look up.
    assert not [c for c in h.calls("gh") if c.startswith("pr list")]


@pytest.mark.parametrize(
    "claude",
    [
        # Orca's own resume of an engineer session has no --settings.
        "claude --resume 0b6c7a52-1f2e-4f7e-9d6a-3c1e2f4a5b6c",
        # t<N>/task must be the whole path segment.
        "claude --settings /Users/me/t77/tasks/x.json",
    ],
    ids=["no-settings", "t77-tasks"],
)
def test_a_session_without_a_task_folder_is_not_an_engineer(
    h: Harness, claude: str
) -> None:
    _blocked(h, "index_status", _table(claude))
    error = _call(h)
    assert OTHER_SESSION in error, error
    assert "工程師 session（claude" not in error and "#77" not in error


def test_the_other_unverified_text_is_read_too(h: Harness) -> None:
    _blocked(h, "index_status", _table(COORDINATOR), NOT_VERIFIED)
    error = _call(h)
    assert error.startswith(_message(NOT_VERIFIED) + " → "), error
    assert OTHER_SESSION in error


def test_each_daemon_gets_its_own_advice(h: Harness) -> None:
    table = _table(COORDINATOR) + (
        f"  710   600 {ENGINEER}\n  810   710 {CBM}\n  910   810 {CBM} --cbm-daemon-internal\n"
    )
    _blocked(h, "index_status", table)
    h.write("branches.txt", "task/1436-old-task\n")
    h.answer("gh_pr_list", [{"number": 1468}])
    error = _call(h)
    first, second = error.split(" → ", 1)[1].split("；")
    assert first.startswith(OTHER_SESSION) and "`! kill 900`" in first
    assert second.startswith("daemon PID 910 的上層是 #1436 工程師 session")
    assert "`close_task.sh 1436`" in second


@pytest.mark.parametrize(
    "table",
    [
        _table(COORDINATOR, daemon=False),
        _table(None),
        "",
        # A shell whose command line only mentions the program and the flag.
        _table(COORDINATOR, daemon=False)
        + f"  990   700 zsh -c ps | grep '{CBM} --cbm-daemon-internal'\n",
    ],
    ids=["no-daemon", "no-claude-above", "no-ps-output", "words-in-a-shell"],
)
def test_no_daemon_or_no_session_above_keeps_the_engines_message(
    h: Harness, table: str
) -> None:
    _blocked(h, "index_status", table)
    assert _call(h) == ENGINE_MESSAGE
    assert h.calls("ps") == ["-axo pid=,ppid=,command="]


def test_windows_keeps_the_engines_message(h: Harness) -> None:
    """#1476 review: on Windows (Git Bash's ps shows no native process) ps is not read."""
    _blocked(h, "index_status", _table(COORDINATOR))
    (h.bin / "uname").write_text(FAKE_UNAME, encoding="utf-8", newline="\n")
    (h.bin / "uname").chmod(0o755)
    assert _call(h) == ENGINE_MESSAGE
    assert h.calls("ps") == []


def test_another_failure_never_reads_the_process_table(h: Harness) -> None:
    _blocked(h, "index_status", _table(COORDINATOR), "segfault\n")
    assert _call(h) == _message("segfault\n")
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
    assert OTHER_SESSION in line["error"]
    assert "`! kill 900`" in line["error"] and RERUN in line["error"]
    assert "worktree_removed" in line["steps"]
